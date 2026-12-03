"""Regression tests for API, DB, auth, and Discord bot security hardening."""

from __future__ import annotations

import base64
import hashlib
import os
import sqlite3
import stat
import time
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import discord
import httpx
import pytest
import respx
from fastapi.testclient import TestClient

from wows_bot.api.app import ApiContainer, create_api_app
from wows_bot.bot.discord_bot import WoWSDiscordBot
from wows_bot.clients.wg_api import WGApiClient
from wows_bot.clients.yuyuko_rank import YuyukoRankClient
from wows_bot.config import Settings
from wows_bot.db.accounts_repo import AccountAuthError, AccountsRepository
from wows_bot.db.repository import Repository, ShipMeta
from wows_bot.db.schema import MIGRATION_V1_SQL, MIGRATION_V2_SQL, MIGRATION_V3_SQL, DatabaseManager
from wows_bot.i18n import I18n
from wows_bot.services.auth import AuthService, SlidingWindowRateLimiter
from wows_bot.services.events import EventBus
from wows_bot.services.mailer import MailerService
from wows_bot.services.queries import QueryService
from wows_bot.services.radar import RadarService


def _build_test_app(
    tmp_path: Path,
    *,
    registration_mode: str = "open",
    with_smtp: bool = False,
) -> tuple[TestClient, ApiContainer, DatabaseManager]:
    dbm = DatabaseManager(tmp_path / "hardening_test.db", watch_interval_ms=10).open()
    repo = Repository(dbm)
    accounts = AccountsRepository(dbm)
    settings = Settings(
        db_path=tmp_path / "hardening_test.db",
        api_enabled=True,
        jwt_secret="test-secret-at-least-32-chars-long-for-hmac",
        registration_mode=registration_mode,  # type: ignore[arg-type]
        default_guild_id="999000111",
        admin_user_ids="777000111",
        discord_oauth_client_id="client_123",
        discord_oauth_client_secret="secret_456",
        api_public_url="https://stats.example.com",
        wg_application_id="test_wg_key",
    )
    mailer = MailerService(settings, send_hook=(AsyncMock() if with_smtp else None))
    wg = WGApiClient("test_wg_key", rate_per_sec=200.0)
    yuyuko = YuyukoRankClient("https://example.invalid", enabled=False)
    queries = QueryService(repo, wg, yuyuko)
    events = EventBus()
    auth = AuthService(settings, accounts, mailer)
    radar = RadarService(repo, accounts, wg, events)

    container = ApiContainer(
        settings=settings,
        repo=repo,
        accounts=accounts,
        auth=auth,
        queries=queries,
        radar=radar,
        events=events,
    )
    app = create_api_app(container)
    return TestClient(app), container, dbm


def _register_and_login(client: TestClient, email: str, password: str = "StrongPassword123!") -> dict[str, str]:
    reg = client.post("/api/v1/auth/register", json={"email": email, "password": password})
    assert reg.status_code == 201
    login = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert login.status_code == 200
    data = login.json()
    return {"access_token": data["access_token"], "refresh_token": data["refresh_token"]}


# ---------------------------------------------------------------------------
# 1. Global request-body cap + /auth/verify-email/form streaming cap
# ---------------------------------------------------------------------------
def test_global_body_cap_rejects_content_length_and_chunked(tmp_path: Path) -> None:
    client, _, dbm = _build_test_app(tmp_path)
    try:
        # > 64 KiB via Content-Length
        big_payload = b'{"email":"a@b.com","password":"' + (b"x" * (65 * 1024)) + b'"}'
        resp = client.post(
            "/api/v1/auth/login",
            content=big_payload,
            headers={"Content-Type": "application/json"},
        )
        assert resp.status_code == 413
        assert resp.json()["detail"] == "request_body_too_large"

        # > 64 KiB via chunked transfer (no Content-Length header)
        def _chunked_over_64k():
            yield b'{"email":"a@b.com","password":"'
            for _ in range(66):
                yield b"a" * 1024
            yield b'"}'

        chunked_resp = client.post(
            "/api/v1/auth/login",
            content=_chunked_over_64k(),
            headers={"Content-Type": "application/json"},
        )
        assert chunked_resp.status_code == 413
        assert chunked_resp.json()["detail"] == "request_body_too_large"
    finally:
        dbm.close()


def test_global_body_cap_exempts_replay_results_up_to_4mib(tmp_path: Path) -> None:
    client, _, dbm = _build_test_app(tmp_path)
    try:
        tokens = _register_and_login(client, "replay@example.com")
        auth_headers = {
            "Authorization": f"Bearer {tokens['access_token']}",
            "Content-Type": "application/json",
        }

        # 100 KiB payload to replay-results must NOT be rejected with 413 by the 64 KiB global cap
        medium_body = b'{"client_version":"14.1.0","results":{"pad":"' + (b"z" * (100 * 1024)) + b'"}}'
        medium_resp = client.post(
            "/api/v1/radar/matches/match-123/replay-results",
            content=medium_body,
            headers=auth_headers,
        )
        assert medium_resp.status_code != 413
        assert medium_resp.status_code == 422  # reaches route validation

        # > 4 MiB via Content-Length to replay-results IS rejected with 413
        over_4m = b"x" * (4 * 1024 * 1024 + 1)
        over_resp = client.post(
            "/api/v1/radar/matches/match-123/replay-results",
            content=over_4m,
            headers=auth_headers,
        )
        assert over_resp.status_code == 413

        # > 4 MiB via chunked stream to replay-results IS rejected with 413
        def _chunked_over_4m():
            chunk = b"x" * (256 * 1024)
            for _ in range(17):  # 4.25 MiB
                yield chunk

        chunked_over = client.post(
            "/api/v1/radar/matches/match-123/replay-results",
            content=_chunked_over_4m(),
            headers=auth_headers,
        )
        assert chunked_over.status_code == 413
    finally:
        dbm.close()


@pytest.mark.asyncio
async def test_verify_email_form_rejects_oversized_stream_without_reading_all(tmp_path: Path) -> None:
    client, _, dbm = _build_test_app(tmp_path)
    try:
        # Content-Length > 4096 rejected immediately with 413
        resp = client.post(
            "/api/v1/auth/verify-email/form",
            content=b"token=" + (b"a" * 5000),
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        assert resp.status_code == 413

        # True ASGI chunked stream > 4096 (under global 64 KiB cap) stops reading early and returns 413
        chunks_read = 0
        sent_messages: list[dict[str, object]] = []

        async def receive() -> dict[str, object]:
            nonlocal chunks_read
            chunks_read += 1
            return {
                "type": "http.request",
                "body": (b"token=" if chunks_read == 1 else b"a") + (b"b" * 1023),
                "more_body": chunks_read < 20,
            }

        async def send(msg: dict[str, object]) -> None:
            sent_messages.append(msg)

        scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "POST",
            "scheme": "http",
            "path": "/api/v1/auth/verify-email/form",
            "raw_path": b"/api/v1/auth/verify-email/form",
            "query_string": b"",
            "headers": [(b"content-type", b"application/x-www-form-urlencoded")],
            "client": ("127.0.0.1", 12345),
            "server": ("testserver", 80),
        }
        await client.app(scope, receive, send)
        start = next(m for m in sent_messages if m["type"] == "http.response.start")
        assert start["status"] == 413
        assert chunks_read <= 5
    finally:
        dbm.close()


# ---------------------------------------------------------------------------
# 2. Parity router per-account rate limit (60/min -> 429 rate_limited)
# ---------------------------------------------------------------------------
def test_parity_router_per_account_rate_limit(tmp_path: Path) -> None:
    client, container, dbm = _build_test_app(tmp_path)
    try:
        container.repo.upsert_ships(
            [ShipMeta(4276041424, "Yamato", "大和", 10, "Battleship", "japan", False, False, "", "", "")]
        )
        tok_a = _register_and_login(client, "usera@example.com")["access_token"]
        tok_b = _register_and_login(client, "userb@example.com")["access_token"]

        headers_a = {"Authorization": f"Bearer {tok_a}"}
        headers_b = {"Authorization": f"Bearer {tok_b}"}

        for i in range(60):
            endpoint = "/api/v1/bindings" if i % 2 == 0 else "/api/v1/follows"
            r = client.get(endpoint, headers=headers_a)
            assert r.status_code == 200, f"request {i + 1} failed with {r.status_code}"

        # 61st request for account A is rate limited across parity routes
        r_limited = client.get("/api/v1/ships/roll", headers=headers_a)
        assert r_limited.status_code == 429
        assert r_limited.json()["detail"] == "rate_limited"

        # Account B has its own independent 60/min bucket
        r_b = client.get("/api/v1/bindings", headers=headers_b)
        assert r_b.status_code == 200
    finally:
        dbm.close()


# ---------------------------------------------------------------------------
# 3. Retain inactive players without polling them
# ---------------------------------------------------------------------------
def test_tracked_accounts_keep_inactive_players_out_of_polling(tmp_path: Path) -> None:
    dbm = DatabaseManager(tmp_path / "prune_test.db", watch_interval_ms=10).open()
    try:
        repo = Repository(dbm)
        accounts = AccountsRepository(dbm)

        # 1. Bound account -> MUST survive
        repo.bind_account(discord_user_id="u1", realm="na", account_id=1001, nickname="BoundPlayer")

        # 2. Active subscription only (no binding) -> MUST survive
        repo.set_subscription(
            realm="na",
            account_id=1002,
            nickname="ActiveSubPlayer",
            guild_id="g1",
            channel_id="c1",
            user_id="u2",
            enabled=True,
        )

        # 3. Disabled subscription only (no binding/follow)
        repo.set_subscription(
            realm="na",
            account_id=1003,
            nickname="DisabledSubPlayer",
            guild_id="g1",
            channel_id="c1",
            user_id="u3",
            enabled=False,
        )

        # 4. Followed via app_follows only -> MUST survive
        acc = accounts.create_email_account(
            email="follower@example.com",
            password_hash="dummy",
            display_name="Follower",
            is_approved=True,
            email_verified=True,
        )
        accounts.add_follow(acc.id, "eu", 1004, "FollowedPlayer")

        # 5. Unreferenced players, including the same account ID in a different realm
        with repo.db.transaction() as tx:
            tx.execute("INSERT INTO tracked_accounts (realm, account_id, nickname) VALUES ('asia', 9999, 'Orphan')")
            tx.execute("INSERT INTO tracked_accounts (realm, account_id, nickname) VALUES ('eu', 1001, 'WrongRealm')")

        assert [a.account_id for a in repo.list_tracked_accounts("na")] == [1001, 1002]
        assert [a.account_id for a in repo.list_tracked_accounts("eu")] == [1004]
        assert repo.list_tracked_accounts("asia") == []

        assert repo.get_tracked_account("na", 1001) is not None
        assert repo.get_tracked_account("na", 1002) is not None
        assert repo.get_tracked_account("eu", 1004) is not None
        assert repo.get_tracked_account("na", 1003) is not None
        assert repo.get_tracked_account("asia", 9999) is not None
        assert repo.get_tracked_account("eu", 1001) is not None
    finally:
        dbm.close()


@pytest.mark.parametrize("tracking", ["binding", "follow", "subscription"])
def test_returning_player_reseeds_without_losing_history(tmp_path: Path, tracking: str) -> None:
    dbm = DatabaseManager(tmp_path / "returning.db").open()
    repo = Repository(dbm)
    accounts = AccountsRepository(dbm)
    owner = accounts.create_email_account(
        email="tracker@example.com", password_hash="dummy", display_name="Tracker", is_approved=True,
    )
    old_ships = {101: {"pvp": {"battles": 200}}}

    def change_tracking(enabled: bool) -> None:
        if tracking == "subscription":
            repo.set_subscription(
                realm="na", account_id=1001, nickname="Captain",
                guild_id="guild", channel_id="channel", user_id="tracker", enabled=enabled,
            )
        elif tracking == "follow":
            if enabled:
                accounts.add_follow(owner.id, "na", 1001, "Captain")
            else:
                accounts.remove_follow(owner.id, "na", 1001)
        elif enabled:
            repo.bind_account(discord_user_id="tracker", realm="na", account_id=1001, nickname="Captain")
        else:
            with dbm.db.transaction() as tx:
                tx.execute("DELETE FROM user_bindings WHERE discord_user_id = 'tracker'")

    try:
        change_tracking(True)
        repo.save_ship_snapshots("na", 1001, old_ships, last_battle_time=1000, daily_snapshot_date="2026-01-01")
        assert repo.get_tracked_account("na", 1001).baseline_seeded
        assert repo.get_local_ship_leaderboard("na", 101)[0]["battles"] == 200

        # Duplicate activation while another reference is still active doesn't reset the baseline.
        change_tracking(True)
        assert repo.get_tracked_account("na", 1001).baseline_seeded
        change_tracking(False)
        assert repo.get_local_ship_leaderboard("na", 101) == []
        assert repo.list_tracked_accounts("na") == []
        assert repo.get_tracked_account("na", 1001).last_battle_time == 1000

        change_tracking(True)
        assert not repo.get_tracked_account("na", 1001).baseline_seeded
        assert repo.get_local_ship_leaderboard("na", 101) == []
        assert repo.get_ship_snapshots("na", 1001) == old_ships
        assert repo.get_daily_snapshot_on_or_before("na", 1001, "2026-01-01")["ships"] == old_ships
    finally:
        dbm.close()


# ---------------------------------------------------------------------------
# 4. Discord bot DM, default guild, and banned user filters
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_discord_bot_rejects_dms_other_guilds_and_banned_users(tmp_path: Path) -> None:
    dbm = DatabaseManager(tmp_path / "bot_filter.db", watch_interval_ms=10).open()
    try:
        repo = Repository(dbm)
        accounts = AccountsRepository(dbm)
        settings = Settings(
            discord_bot_token="fake-token",
            default_guild_id="815711272262828063",
            default_auto_post_channel_id="1576054680713166848",
            restrict_to_bound_channel=False,
            admin_user_ids="363790401582268416",
            data_dir=tmp_path,
            db_path=tmp_path / "bot_filter.db",
        )
        bot = WoWSDiscordBot(
            settings=settings,
            repo=repo,
            wg=MagicMock(),
            yuyuko_rank=MagicMock(),
            renderer=MagicMock(),
            i18n=I18n(settings.locales_dir),
            accounts_repo=accounts,
        )

        def _make_msg(
            *,
            user_id: int,
            guild_id: int | None,
            channel_id: int = 1576054680713166848,
            content: str = "wws help",
        ) -> MagicMock:
            m = MagicMock(spec=discord.Message)
            m.content = content
            m.author = MagicMock(spec=discord.Member)
            m.author.id = user_id
            m.author.bot = False
            m.author.guild_permissions = discord.Permissions(administrator=False)
            if guild_id is None:
                m.guild = None
            else:
                m.guild = MagicMock()
                m.guild.id = guild_id
                m.guild.owner_id = 999
            m.channel = MagicMock()
            m.channel.id = channel_id
            m.channel.send = AsyncMock()
            m.to_reference = MagicMock(return_value=None)
            return m

        # DM rejected in both _should_accept_channel and on_message
        dm_msg = _make_msg(user_id=11111, guild_id=None)
        assert bot._should_accept_channel(dm_msg, "help") is False
        await bot.on_message(dm_msg)
        dm_msg.channel.send.assert_not_awaited()

        # Other guild rejected when DEFAULT_GUILD_ID is configured
        other_guild_msg = _make_msg(user_id=11111, guild_id=1234567890)
        assert bot._should_accept_channel(other_guild_msg, "help") is False
        await bot.on_message(other_guild_msg)
        other_guild_msg.channel.send.assert_not_awaited()

        # Allowed guild + unlinked Discord user succeeds
        ok_msg = _make_msg(user_id=22222, guild_id=815711272262828063)
        assert bot._should_accept_channel(ok_msg, "help") is True
        await bot.on_message(ok_msg)
        ok_msg.channel.send.assert_awaited_once()

        # Linked app account that is banned (is_active=0) is ignored
        banned_acc = accounts.upsert_discord_account(
            discord_user_id="33333",
            discord_username="BannedUser",
            display_name="BannedUser",
            avatar_url="",
            is_approved=True,
            is_admin=False,
        )
        accounts.set_account_active(banned_acc.id, active=False, admin_actor="admin")
        banned_msg = _make_msg(user_id=33333, guild_id=815711272262828063)
        await bot.on_message(banned_msg)
        banned_msg.channel.send.assert_not_awaited()

        # Re-activating the account restores Discord command access
        accounts.set_account_active(banned_acc.id, active=True, admin_actor="admin")
        unbanned_msg = _make_msg(user_id=33333, guild_id=815711272262828063)
        await bot.on_message(unbanned_msg)
        unbanned_msg.channel.send.assert_awaited_once()
    finally:
        dbm.close()


# ---------------------------------------------------------------------------
# 5. unlink_discord_account revokes all app_sessions
# ---------------------------------------------------------------------------
def test_unlink_discord_revokes_all_sessions_and_refresh_tokens(tmp_path: Path) -> None:
    client, container, dbm = _build_test_app(tmp_path, registration_mode="open", with_smtp=False)
    try:
        tokens1 = _register_and_login(client, "unlink@example.com")
        tokens2 = client.post(
            "/api/v1/auth/login",
            json={"email": "unlink@example.com", "password": "StrongPassword123!", "device_name": "Device 2"},
        ).json()

        acc = container.accounts.get_account_by_email("unlink@example.com")
        assert acc is not None
        container.accounts.link_discord_account(
            app_account_id=acc.id,
            discord_user_id="555000111",
            discord_username="sailor",
            avatar_url="",
            grant_approved=True,
        )

        # Confirm two active sessions exist before unlinking
        assert len(container.accounts.get_active_sessions_for_accounts([acc.id])[acc.id]) == 2

        unlinked = client.post(
            "/api/v1/auth/unlink-discord",
            headers={"Authorization": f"Bearer {tokens1['access_token']}"},
        )
        assert unlinked.status_code == 200
        assert unlinked.json()["account"]["discord_linked"] is False

        # All app_sessions must now be revoked; both refresh tokens and old access token fail
        assert container.accounts.get_active_sessions_for_accounts([acc.id])[acc.id] == []
        assert client.post("/api/v1/auth/refresh", json={"refresh_token": tokens1["refresh_token"]}).status_code == 401
        assert client.post("/api/v1/auth/refresh", json={"refresh_token": tokens2["refresh_token"]}).status_code == 401
        assert (
            client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {tokens1['access_token']}"}).status_code
            == 401
        )
    finally:
        dbm.close()


# ---------------------------------------------------------------------------
# 6. Login lockout: only record existing accounts + dedicated limiter
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_login_lockout_only_records_existing_accounts_and_resists_ip_churn(tmp_path: Path) -> None:
    _, container, dbm = _build_test_app(tmp_path, registration_mode="open", with_smtp=False)
    try:
        # Use a tiny rate_limiter capacity to simulate heavy IP-limit churn
        container.auth.rate_limiter = SlidingWindowRateLimiter(max_keys=5)
        await container.auth.register_email(
            email="real@example.com",
            password="RealPassword123!",
        )

        # Non-existent email: even 10 failures must NOT record in login_fail_limiter or lock out
        for _ in range(10):
            with pytest.raises(AccountAuthError, match="invalid_credentials"):
                await container.auth.login_email(email="nobody@example.com", password="WrongPassword123!")
        assert container.auth.login_fail_limiter.is_limited("login_fail:nobody@example.com", limit=1, window_seconds=300) is False

        # Existing email: 8 failed attempts trigger lockout
        for _ in range(8):
            with pytest.raises(AccountAuthError, match="invalid_credentials"):
                await container.auth.login_email(email="real@example.com", password="WrongPassword123!")

        # Flood main rate_limiter with IP churn well past its max_keys=5
        for idx in range(50):
            container.auth.rate_limiter.allow(f"login:ip:10.0.0.{idx}", limit=25, window_seconds=300)

        # Dedicated login_fail_limiter MUST still enforce the lockout
        with pytest.raises(AccountAuthError, match="too_many_failed_attempts"):
            await container.auth.login_email(email="real@example.com", password="RealPassword123!")
    finally:
        dbm.close()


# ---------------------------------------------------------------------------
# 7. Pre-open DB backup chmod 0600 and retention of newest 5 backups
# ---------------------------------------------------------------------------
def test_pre_open_backup_sets_0600_and_keeps_newest_five(tmp_path: Path) -> None:
    db_path = tmp_path / "wows_bot.db"
    conn = sqlite3.connect(str(db_path))
    try:
        for stmt in (*MIGRATION_V1_SQL, *MIGRATION_V2_SQL, *MIGRATION_V3_SQL):
            conn.execute(stmt)
        conn.execute("PRAGMA user_version = 3")
        conn.commit()
    finally:
        conn.close()

    # Pre-seed 6 older backups with staggered mtimes
    old_backups: list[Path] = []
    base_ts = int(time.time()) - 1000
    for i in range(6):
        p = tmp_path / f"wows_bot.db.v2.{base_ts + i * 10}.bak"
        p.write_bytes(b"old-backup")
        os.utime(p, (base_ts + i * 10, base_ts + i * 10))
        old_backups.append(p)

    dbm = DatabaseManager(db_path, watch_interval_ms=10).open()
    try:
        remaining = sorted(tmp_path.glob("wows_bot.db.v*.bak"))
        assert len(remaining) == 5
        # The 2 oldest pre-seeded backups were pruned; the newly created v3 backup survived
        assert not old_backups[0].exists()
        assert not old_backups[1].exists()
        new_backups = list(tmp_path.glob("wows_bot.db.v3.*.bak"))
        assert len(new_backups) == 1
        assert stat.S_IMODE(new_backups[0].stat().st_mode) == 0o600
    finally:
        dbm.close()


# ---------------------------------------------------------------------------
# 9. Discord OAuth loopback exchange-code TTL shortened to 15s
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_discord_oauth_exchange_code_ttl_is_15_seconds(tmp_path: Path) -> None:
    _, container, dbm = _build_test_app(tmp_path)
    try:
        verifier = "v" * 48
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode("ascii")
        started = container.auth.start_discord_oauth(
            purpose="login",
            code_challenge=challenge,
            local_redirect_port=45678,
        )
        state = started["state"]

        with respx.mock() as mock:
            mock.post("https://discord.com/api/v10/oauth2/token").mock(
                return_value=httpx.Response(200, json={"access_token": "tok"})
            )
            mock.get("https://discord.com/api/v10/users/@me").mock(
                return_value=httpx.Response(200, json={"id": "987654", "username": "admiral"})
            )
            mock.get("https://discord.com/api/v10/users/@me/guilds").mock(
                return_value=httpx.Response(200, json=[{"id": "999000111"}])
            )
            before = time.monotonic()
            await container.auth.handle_discord_callback(code="discord_code", state=state)
            after = time.monotonic()

        pending = container.auth._oauth_states[state]
        assert before + 14.0 <= pending.exchange_expires_at <= after + 15.5
    finally:
        await container.auth.aclose()
        dbm.close()
