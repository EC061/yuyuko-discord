"""Authentication, Argon2id hashing, JWT, Discord OAuth2 PKCE/loopback, and rate limiting."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import secrets
import time
import unicodedata
from collections import deque
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode

import httpx
import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from wows_bot.config import Settings
from wows_bot.db.accounts_repo import (
    AccountAuthError,
    AccountsRepository,
    AppAccount,
    normalize_email,
)
from wows_bot.services.mailer import MailerService

DISCORD_API_BASE = "https://discord.com/api/v10"
DISCORD_AUTHORIZE_URL = "https://discord.com/oauth2/authorize"
MAX_EPHEMERAL_ENTRIES = 4096


@dataclass(slots=True)
class _DiscordIdentity:
    discord_user_id: str
    discord_username: str
    display_name: str
    avatar_url: str
    in_guild: bool


@dataclass(slots=True)
class _OAuthPendingState:
    state: str
    purpose: str  # "login" | "link"
    app_account_id: str | None
    code_challenge: str
    local_redirect_port: int
    expires_at: float
    exchange_code: str | None = None
    discord_identity: _DiscordIdentity | None = None
    exchange_expires_at: float = 0.0


class SlidingWindowRateLimiter:
    """In-memory per-key sliding-window rate limiter with bounded memory."""

    def __init__(self, max_keys: int = 10000) -> None:
        self._max_keys = max_keys
        self._buckets: dict[str, deque[float]] = {}

    def _get_bucket(self, key: str, cutoff: float) -> deque[float]:
        if len(self._buckets) >= self._max_keys and key not in self._buckets:
            stale = [k for k, q in self._buckets.items() if not q or q[-1] < cutoff]
            for k in stale:
                self._buckets.pop(k, None)
            if len(self._buckets) >= self._max_keys:
                self._buckets.pop(next(iter(self._buckets)), None)
        q = self._buckets.setdefault(key, deque())
        while q and q[0] < cutoff:
            q.popleft()
        return q

    def allow(self, key: str, *, limit: int, window_seconds: float) -> bool:
        now = time.monotonic()
        q = self._get_bucket(key, now - window_seconds)
        if len(q) >= limit:
            return False
        q.append(now)
        return True

    def is_limited(self, key: str, *, limit: int, window_seconds: float) -> bool:
        now = time.monotonic()
        q = self._buckets.get(key)
        if q is None:
            return False
        cutoff = now - window_seconds
        while q and q[0] < cutoff:
            q.popleft()
        return len(q) >= limit

    def record(self, key: str, *, window_seconds: float) -> None:
        now = time.monotonic()
        q = self._get_bucket(key, now - window_seconds)
        q.append(now)


def _pkce_s256(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def _validate_password_strength(password: str) -> None:
    if len(password) < 10:
        raise ValueError("Password must be at least 10 characters long")
    if len(password) > 128:
        raise ValueError("Password is too long (max 128 characters)")


def _validate_email_format(email: str) -> str:
    if any(ch.isspace() or unicodedata.category(ch) in ("Cc", "Cf") for ch in email.strip()):
        raise ValueError("Invalid email address")
    norm = normalize_email(email)
    if "@" not in norm or len(norm) > 254 or norm.count("@") != 1:
        raise ValueError("Invalid email address")
    local, _, domain = norm.partition("@")
    if not local or not domain or "." not in domain:
        raise ValueError("Invalid email address")
    if any(ch.isspace() or unicodedata.category(ch) in ("Cc", "Cf") for ch in norm):
        raise ValueError("Invalid email address")
    return norm


def _validate_jwt_secret(settings: Settings) -> str:
    raw = settings.jwt_secret.strip()
    if not raw:
        if settings.api_enabled:
            raise RuntimeError(
                "JWT_SECRET (>= 32 chars) must be explicitly configured when API_ENABLED=true"
            )
        return secrets.token_urlsafe(48)
    if len(raw) < 32 or raw.lower().startswith("replace_with_"):
        raise RuntimeError("JWT_SECRET must be at least 32 characters and not a placeholder value")
    return raw


class AuthService:
    """Orchestrates email+password auth, Discord OAuth2 PKCE, JWTs, WS tickets, and linking."""

    def __init__(
        self,
        settings: Settings,
        accounts_repo: AccountsRepository,
        mailer: MailerService,
        *,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.settings = settings
        self.accounts = accounts_repo
        self.mailer = mailer
        self._owns_client = http_client is None
        self._http = http_client or httpx.AsyncClient(timeout=15.0, http2=False, follow_redirects=False)
        # OWASP recommended Argon2id parameters: m=19 MiB, t=2, p=1
        self._hasher = PasswordHasher(time_cost=2, memory_cost=19456, parallelism=1)
        # Bound concurrent Argon2 hashes to protect container RAM (1536m) & block mass-login DoS
        self._hash_sem = asyncio.Semaphore(2)
        self._oauth_states: dict[str, _OAuthPendingState] = {}
        self._exchange_index: dict[str, str] = {}
        self._ws_tickets: dict[str, tuple[str, str | None, float]] = {}
        self._mail_tasks: set[asyncio.Task[Any]] = set()
        self.rate_limiter = SlidingWindowRateLimiter()
        self._runtime_secret = _validate_jwt_secret(settings)

    async def aclose(self) -> None:
        if self._mail_tasks:
            await asyncio.gather(*list(self._mail_tasks), return_exceptions=True)
        if self._owns_client:
            await self._http.aclose()

    def is_effective_admin(self, account: AppAccount) -> bool:
        """Dynamic admin check derived strictly from ADMIN_USER_IDS (never sticky)."""
        return bool(account.discord_user_id and account.discord_user_id in self.settings.admin_user_id_set)

    def public_account_dict(self, account: AppAccount) -> dict[str, Any]:
        return account.to_public_dict(admin_user_ids=self.settings.admin_user_id_set)

    def _spawn_mail(self, coro: Any) -> None:
        task = asyncio.create_task(coro)
        self._mail_tasks.add(task)
        task.add_done_callback(self._mail_tasks.discard)

    # ------------------------------------------------------------------
    # Argon2id Hashing (offloaded to thread + semaphore-capped)
    # ------------------------------------------------------------------
    async def hash_password(self, password: str) -> str:
        async with self._hash_sem:
            return await asyncio.to_thread(self._hasher.hash, password)

    async def verify_password(self, password_hash: str, password: str) -> bool:
        async with self._hash_sem:
            try:
                return await asyncio.to_thread(self._hasher.verify, password_hash, password)
            except (VerifyMismatchError, VerificationError, InvalidHashError):
                return False

    # ------------------------------------------------------------------
    # JWT Access Tokens & WebSocket Tickets
    # ------------------------------------------------------------------
    def issue_access_token(self, account: AppAccount, *, family_id: str | None = None) -> str:
        now = int(time.time())
        payload: dict[str, Any] = {
            "sub": account.id,
            "tv": account.token_version,
            "iat": now,
            "exp": now + self.settings.access_token_ttl_seconds,
            "typ": "access",
        }
        if family_id:
            payload["fam"] = family_id
        return jwt.encode(
            payload,
            self._runtime_secret,
            algorithm="HS256",
            headers={"kid": self.settings.jwt_kid},
        )

    def verify_access_token_with_session(self, token: str) -> tuple[AppAccount, str | None]:
        try:
            header = jwt.get_unverified_header(token)
            if header.get("kid") != self.settings.jwt_kid:
                raise AccountAuthError("unknown_key_id")
            payload = jwt.decode(
                token,
                self._runtime_secret,
                algorithms=["HS256"],
                options={"require": ["sub", "tv", "exp", "typ"]},
            )
        except AccountAuthError:
            raise
        except jwt.PyJWTError as exc:
            raise AccountAuthError("invalid_access_token") from exc

        if payload.get("typ") != "access":
            raise AccountAuthError("invalid_token_type")

        account = self.accounts.get_account_by_id(str(payload["sub"]))
        if account is None or not account.is_active:
            raise AccountAuthError("account_not_active")
        if int(payload["tv"]) != account.token_version:
            raise AccountAuthError("token_revoked")
        fam = payload.get("fam")
        fam_str = str(fam) if fam else None
        if fam_str is not None and not self.accounts.is_session_family_active(account.id, fam_str):
            raise AccountAuthError("session_revoked")
        return account, fam_str

    def verify_access_token(self, token: str) -> AppAccount:
        account, _ = self.verify_access_token_with_session(token)
        return account

    def issue_ws_ticket(
        self, account_id: str, *, family_id: str | None = None, ttl_seconds: float = 45.0
    ) -> str:
        now = time.monotonic()
        self._prune_ephemeral(now)
        if len(self._ws_tickets) >= MAX_EPHEMERAL_ENTRIES:
            self._ws_tickets.pop(next(iter(self._ws_tickets)), None)
        ticket = secrets.token_urlsafe(32)
        self._ws_tickets[ticket] = (account_id, family_id, now + ttl_seconds)
        return ticket

    def consume_ws_ticket(self, ticket: str) -> tuple[AppAccount, str | None]:
        now = time.monotonic()
        entry = self._ws_tickets.pop(ticket, None)
        if entry is None:
            raise AccountAuthError("invalid_ws_ticket")
        acc_id, family_id, exp = entry
        if now > exp:
            raise AccountAuthError("expired_ws_ticket")
        account = self.accounts.get_account_by_id(acc_id)
        if account is None or not account.is_active or not account.is_approved:
            raise AccountAuthError("account_not_authorized")
        if family_id is not None and not self.accounts.is_session_family_active(account.id, family_id):
            raise AccountAuthError("session_revoked")
        return account, family_id

    def issue_token_pair(self, account: AppAccount, *, device_name: str = "") -> dict[str, Any]:
        _, family_id, refresh_token = self.accounts.create_session(
            account.id,
            device_name=device_name,
            ttl_days=self.settings.refresh_token_ttl_days,
        )
        self.accounts.touch_login(account.id)
        return {
            "access_token": self.issue_access_token(account, family_id=family_id),
            "refresh_token": refresh_token,
            "token_type": "bearer",
            "expires_in": self.settings.access_token_ttl_seconds,
            "account": self.public_account_dict(account),
        }

    # ------------------------------------------------------------------
    # Email + Password Registration, Login, Verification, Password Reset
    # ------------------------------------------------------------------
    async def register_email(
        self,
        *,
        email: str,
        password: str,
        display_name: str = "",
        invite_code: str | None = None,
    ) -> dict[str, Any]:
        norm_email = _validate_email_format(email)
        _validate_password_strength(password)
        pw_hash = await self.hash_password(password)

        auto_approve = self.settings.registration_mode == "open"
        email_verified = not self.mailer.is_enabled

        account = self.accounts.create_email_account(
            email=norm_email,
            password_hash=pw_hash,
            display_name=display_name,
            is_approved=auto_approve,
            email_verified=email_verified,
            invite_code=invite_code,
        )

        verification_sent = False
        if self.mailer.is_enabled:
            tok = self.accounts.create_email_action_token(account.id, "verify_email", ttl_seconds=1800)
            verification_sent = await self.mailer.send_verification_email(norm_email, tok)

        return {
            "account": self.public_account_dict(account),
            "verification_sent": verification_sent,
            "requires_verification": not account.email_verified,
            "requires_approval": not account.is_approved,
        }

    async def login_email(
        self,
        *,
        email: str,
        password: str,
        device_name: str = "",
    ) -> dict[str, Any]:
        norm_email = normalize_email(email)
        if self.rate_limiter.is_limited(f"login_fail:{norm_email}", limit=8, window_seconds=300):
            raise AccountAuthError("too_many_failed_attempts")

        account = self.accounts.get_account_by_email(norm_email)
        if account is None or not account.password_hash:
            # Dummy Argon2 verification to avoid email-existence timing oracle
            await self.verify_password(
                "$argon2id$v=19$m=19456,t=2,p=1$AAAAAAAAAAAAAAAAAAAAAA$AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
                password,
            )
            self.rate_limiter.record(f"login_fail:{norm_email}", window_seconds=300)
            raise AccountAuthError("invalid_credentials")

        ok = await self.verify_password(account.password_hash, password)
        if not ok:
            self.rate_limiter.record(f"login_fail:{norm_email}", window_seconds=300)
            raise AccountAuthError("invalid_credentials")
        if not account.is_active:
            raise AccountAuthError("account_disabled")
        if self.mailer.is_enabled and not account.email_verified:
            raise AccountAuthError("email_not_verified")

        return self.issue_token_pair(account, device_name=device_name)

    async def add_email_to_account(
        self,
        account: AppAccount,
        *,
        email: str,
        password: str,
    ) -> dict[str, Any]:
        norm_email = _validate_email_format(email)
        _validate_password_strength(password)
        pw_hash = await self.hash_password(password)
        email_verified = not self.mailer.is_enabled
        updated = self.accounts.set_email_and_password(
            account.id,
            email=norm_email,
            password_hash=pw_hash,
            email_verified=email_verified,
        )
        verification_sent = False
        if self.mailer.is_enabled:
            tok = self.accounts.create_email_action_token(updated.id, "verify_email", ttl_seconds=1800)
            verification_sent = await self.mailer.send_verification_email(norm_email, tok)
        return {
            "account": self.public_account_dict(updated),
            "verification_sent": verification_sent,
        }

    def verify_email_token(self, raw_token: str) -> bool:
        acc_id = self.accounts.consume_email_action_token(raw_token, "verify_email")
        if acc_id is None:
            return False
        self.accounts.mark_email_verified(acc_id)
        return True

    async def resend_verification_email(self, email: str) -> bool:
        """Uniform response; queues SMTP send asynchronously to avoid timing enumeration."""
        norm = normalize_email(email)
        if not self.rate_limiter.allow(f"resend_verify:{norm}", limit=3, window_seconds=3600):
            return True
        account = self.accounts.get_account_by_email(norm)
        if account is None or not account.is_active or not account.email or account.email_verified:
            return True
        if self.mailer.is_enabled:
            tok = self.accounts.create_email_action_token(account.id, "verify_email", ttl_seconds=1800)
            self._spawn_mail(self.mailer.send_verification_email(account.email, tok))
        return True

    async def request_password_reset(self, email: str) -> bool:
        """Uniform response & background SMTP send to prevent email-existence timing oracles."""
        norm = normalize_email(email)
        if not self.rate_limiter.allow(f"pwreset_email:{norm}", limit=3, window_seconds=3600):
            return True
        account = self.accounts.get_account_by_email(norm)
        if account is None or not account.is_active or not account.email:
            return True
        if self.mailer.is_enabled:
            tok = self.accounts.create_email_action_token(account.id, "reset_password", ttl_seconds=1800)
            self._spawn_mail(self.mailer.send_password_reset_email(account.email, tok))
        return True

    async def confirm_password_reset(self, *, raw_token: str, new_password: str) -> str | None:
        _validate_password_strength(new_password)
        acc_id = self.accounts.consume_email_action_token(raw_token, "reset_password")
        if acc_id is None:
            return None
        pw_hash = await self.hash_password(new_password)
        self.accounts.update_password_and_revoke_sessions(acc_id, pw_hash)
        return acc_id

    def refresh_tokens(self, refresh_token: str, *, device_name: str = "") -> dict[str, Any]:
        account, family_id, new_refresh = self.accounts.rotate_refresh_session(
            refresh_token, device_name=device_name
        )
        return {
            "access_token": self.issue_access_token(account, family_id=family_id),
            "refresh_token": new_refresh,
            "token_type": "bearer",
            "expires_in": self.settings.access_token_ttl_seconds,
            "account": self.public_account_dict(account),
        }

    # ------------------------------------------------------------------
    # Discord OAuth2 (Registered HTTPS Callback + PKCE + 127.0.0.1 Handoff)
    # ZERO DB mutations happen in /callback — linking/upsert runs ONLY in /exchange
    # after PKCE verification (and matching Bearer token check for `link`)!
    # ------------------------------------------------------------------
    def start_discord_oauth(
        self,
        *,
        purpose: str,
        code_challenge: str,
        local_redirect_port: int,
        app_account_id: str | None = None,
    ) -> dict[str, str]:
        if not self.settings.discord_oauth_configured:
            raise RuntimeError("Discord OAuth2 is not configured on the server")
        if purpose not in ("login", "link"):
            raise ValueError("Invalid OAuth purpose")
        if purpose == "link" and not app_account_id:
            raise ValueError("app_account_id required for link purpose")
        if not (1024 <= local_redirect_port <= 65535):
            raise ValueError("local_redirect_port must be between 1024 and 65535")
        if len(code_challenge) < 32 or len(code_challenge) > 128:
            raise ValueError("Invalid PKCE code_challenge")

        now = time.monotonic()
        self._prune_ephemeral(now)
        if len(self._oauth_states) >= MAX_EPHEMERAL_ENTRIES:
            raise RuntimeError("oauth_state_capacity_exceeded")

        state = secrets.token_urlsafe(24)
        self._oauth_states[state] = _OAuthPendingState(
            state=state,
            purpose=purpose,
            app_account_id=app_account_id,
            code_challenge=code_challenge,
            local_redirect_port=local_redirect_port,
            expires_at=now + 600.0,
        )

        scopes = ["identify"]
        if self.settings.default_guild_id:
            scopes.append("guilds")

        query = urlencode(
            {
                "client_id": self.settings.discord_oauth_client_id,
                "response_type": "code",
                "redirect_uri": self.settings.resolved_discord_redirect_uri,
                "scope": " ".join(scopes),
                "state": state,
                "prompt": "consent",
            }
        )
        return {
            "authorize_url": f"{DISCORD_AUTHORIZE_URL}?{query}",
            "state": state,
        }

    async def handle_discord_callback(
        self, *, code: str | None, state: str, error: str | None = None
    ) -> str:
        """Exchange Discord auth code server-side WITHOUT mutating DB yet; redirect to 127.0.0.1."""
        now = time.monotonic()
        pending = self._oauth_states.get(state)
        if pending is None or now > pending.expires_at or pending.exchange_code is not None:
            raise AccountAuthError("invalid_or_expired_oauth_state")

        if error or not code:
            self._oauth_states.pop(state, None)
            qs = urlencode({"error": (error or "access_denied")[:64], "state": state})
            return f"http://127.0.0.1:{pending.local_redirect_port}/callback?{qs}"

        try:
            token_resp = await self._http.post(
                f"{DISCORD_API_BASE}/oauth2/token",
                data={
                    "client_id": self.settings.discord_oauth_client_id,
                    "client_secret": self.settings.discord_oauth_client_secret,
                    "grant_type": "authorization_code",
                    "code": code,
                    "redirect_uri": self.settings.resolved_discord_redirect_uri,
                },
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
            if token_resp.status_code >= 400:
                raise AccountAuthError("discord_token_exchange_failed")
            token_data = token_resp.json()
            access_tok = str(token_data.get("access_token") or "")
            if not access_tok:
                raise AccountAuthError("discord_token_missing")

            headers = {"Authorization": f"Bearer {access_tok}"}
            me_resp = await self._http.get(f"{DISCORD_API_BASE}/users/@me", headers=headers)
            if me_resp.status_code >= 400:
                raise AccountAuthError("discord_user_fetch_failed")
            me = me_resp.json()

            discord_uid = str(me["id"])
            discord_username = str(me.get("username") or "")
            display_name = str(me.get("global_name") or discord_username)
            avatar_hash = me.get("avatar")
            avatar_url = (
                f"https://cdn.discordapp.com/avatars/{discord_uid}/{avatar_hash}.png"
                if avatar_hash
                else ""
            )

            in_guild = False
            if self.settings.default_guild_id:
                guilds_resp = await self._http.get(f"{DISCORD_API_BASE}/users/@me/guilds", headers=headers)
                if guilds_resp.status_code < 400:
                    guilds = guilds_resp.json() or []
                    in_guild = any(str(g.get("id")) == str(self.settings.default_guild_id) for g in guilds)
        except Exception:
            # Consume state on any failure so codes/states cannot be retried
            self._oauth_states.pop(state, None)
            raise

        exchange_code = secrets.token_urlsafe(32)
        pending.exchange_code = exchange_code
        pending.discord_identity = _DiscordIdentity(
            discord_user_id=discord_uid,
            discord_username=discord_username,
            display_name=display_name,
            avatar_url=avatar_url,
            in_guild=in_guild,
        )
        pending.exchange_expires_at = time.monotonic() + 60.0
        self._exchange_index[exchange_code] = state

        qs = urlencode({"exchange_code": exchange_code, "state": state})
        return f"http://127.0.0.1:{pending.local_redirect_port}/callback?{qs}"

    def exchange_discord_code(
        self,
        *,
        exchange_code: str,
        state: str,
        code_verifier: str,
        caller_account_id: str | None = None,
        device_name: str = "",
    ) -> dict[str, Any]:
        """Verify PKCE (+ Bearer ownership for `link`), then atomically commit login/link."""
        mapped_state = self._exchange_index.pop(exchange_code, None)
        pending = self._oauth_states.pop(state, None)
        if (
            mapped_state != state
            or pending is None
            or pending.exchange_code != exchange_code
            or pending.discord_identity is None
        ):
            raise AccountAuthError("invalid_exchange_code")

        if time.monotonic() > pending.exchange_expires_at:
            raise AccountAuthError("expired_exchange_code")

        if not secrets.compare_digest(_pkce_s256(code_verifier), pending.code_challenge):
            raise AccountAuthError("pkce_verification_failed")

        ident = pending.discord_identity
        is_admin = ident.discord_user_id in self.settings.admin_user_id_set
        grant_approved = is_admin or ident.in_guild or self.settings.registration_mode == "open"

        if pending.purpose == "link":
            if not caller_account_id or caller_account_id != pending.app_account_id:
                raise AccountAuthError("link_bearer_mismatch")
            account = self.accounts.link_discord_account(
                app_account_id=pending.app_account_id,
                discord_user_id=ident.discord_user_id,
                discord_username=ident.discord_username,
                avatar_url=ident.avatar_url,
                grant_approved=grant_approved,
                grant_admin=False,  # Admin is evaluated dynamically from ADMIN_USER_IDS
            )
        else:
            account = self.accounts.upsert_discord_account(
                discord_user_id=ident.discord_user_id,
                discord_username=ident.discord_username,
                display_name=ident.display_name,
                avatar_url=ident.avatar_url,
                is_approved=grant_approved,
                is_admin=is_admin,
            )

        if not account.is_active:
            raise AccountAuthError("account_disabled")

        return self.issue_token_pair(account, device_name=device_name)

    def _prune_ephemeral(self, now: float) -> None:
        expired_states = [
            s
            for s, st in self._oauth_states.items()
            if now > max(st.expires_at, st.exchange_expires_at)
        ]
        for s in expired_states:
            st = self._oauth_states.pop(s, None)
            if st and st.exchange_code:
                self._exchange_index.pop(st.exchange_code, None)
        expired_tickets = [t for t, (_, _, exp) in self._ws_tickets.items() if now > exp]
        for t in expired_tickets:
            self._ws_tickets.pop(t, None)
