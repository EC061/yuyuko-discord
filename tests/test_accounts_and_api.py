"""Tests for unified accounts, SMTP tokens, OAuth2 PKCE, link/merge/unlink, and FastAPI endpoints."""

from __future__ import annotations

import base64
import hashlib
import sqlite3
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock, Mock
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
import respx
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from wows_bot.api.app import ApiContainer, create_api_app
from wows_bot.clients.wg_api import WGApiClient
from wows_bot.clients.yuyuko_rank import YuyukoRankClient
from wows_bot.config import Settings
from wows_bot.db.accounts_repo import AccountsRepository
from wows_bot.db.repository import BattleRecordInput, Repository, ShipMeta
from wows_bot.db.schema import MIGRATION_V1_SQL, MIGRATION_V2_SQL, MIGRATION_V3_SQL, DatabaseManager
from wows_bot.services.auth import AuthService
from wows_bot.services.events import EventBus
from wows_bot.services.mailer import MailerService
from wows_bot.services.pr import ExpectedShipValues
from wows_bot.services.queries import QueryService
from wows_bot.services.radar import RadarService


def _pkce_pair() -> tuple[str, str]:
    verifier = "a" * 48
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


def _build_test_app(
    tmp_path: Path,
    *,
    registration_mode: str = "guild_or_invite",
    capture_emails: list[tuple[str, str, str]] | None = None,
    with_smtp: bool = True,
) -> tuple[TestClient, ApiContainer, DatabaseManager]:
    dbm = DatabaseManager(tmp_path / "api_test.db").open()
    repo = Repository(dbm)
    accounts = AccountsRepository(dbm)
    settings = Settings(
        db_path=tmp_path / "api_test.db",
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

    async def _send_hook(to_email: str, subject: str, body: str) -> None:
        if capture_emails is not None:
            capture_emails.append((to_email, subject, body))

    mailer = MailerService(settings, send_hook=_send_hook if with_smtp else None)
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


def test_schema_v3_to_v4_migration_preserves_discord_bindings(tmp_path: Path) -> None:
    db_path = tmp_path / "v3.db"
    conn = sqlite3.connect(str(db_path))
    for stmt in (*MIGRATION_V1_SQL, *MIGRATION_V2_SQL, *MIGRATION_V3_SQL):
        conn.execute(stmt)
    now = int(time.time())
    conn.execute(
        """
        INSERT INTO user_bindings (discord_user_id, realm, account_id, nickname, is_default, created_at, updated_at)
        VALUES ('123456', 'na', 1001, 'OldSailor', 1, ?, ?)
        """,
        (now, now),
    )
    conn.execute("PRAGMA user_version = 3")
    conn.commit()
    conn.close()

    dbm = DatabaseManager(db_path).open()
    try:
        repo = Repository(dbm)
        binding = repo.get_default_binding("123456")
        assert binding is not None
        assert binding.nickname == "OldSailor"
        # Verify v4 tables exist and backup was taken
        assert list(tmp_path.glob("v3.db.v3.*.bak"))
        assert dbm.db.query("SELECT COUNT(*) AS c FROM app_accounts")[0]["c"] == 0
    finally:
        dbm.close()


def test_email_registration_smtp_verify_reset_and_refresh_reuse(tmp_path: Path) -> None:
    sent: list[tuple[str, str, str]] = []
    client, container, dbm = _build_test_app(tmp_path, registration_mode="guild_or_invite", capture_emails=sent)
    try:
        # 1. Register without invite -> fail-closed is_approved=False, email_verified=False
        r = client.post(
            "/api/v1/auth/register",
            json={"email": "Captain@Example.com", "password": "SuperSecurePassword123!", "display_name": "Cap"},
        )
        assert r.status_code == 201
        data = r.json()
        assert data["account"]["is_approved"] is False
        assert data["account"]["email_verified"] is False
        assert len(sent) == 1

        # Cannot login before verifying email
        r_login = client.post(
            "/api/v1/auth/login",
            json={"email": "captain@example.com", "password": "SuperSecurePassword123!"},
        )
        assert r_login.status_code == 403

        # Extract token from verification email and verify
        token_line = next(line for line in sent[0][2].splitlines() if line.startswith("Verification Token:"))
        verify_tok = token_line.split(":", 1)[1].strip()
        assert client.post("/api/v1/auth/verify-email", json={"token": verify_tok}).status_code == 200

        # Login succeeds, but approved endpoints return 403 until approved!
        r_login2 = client.post(
            "/api/v1/auth/login",
            json={"email": "captain@example.com", "password": "SuperSecurePassword123!"},
        )
        assert r_login2.status_code == 200
        toks = r_login2.json()
        access = toks["access_token"]
        refresh1 = toks["refresh_token"]

        assert client.get("/api/v1/bindings", headers={"Authorization": f"Bearer {access}"}).status_code == 403

        # Admin approves account -> parity endpoints now work!
        container.accounts.set_account_approval(data["account"]["id"], approved=True, admin_actor="admin")
        assert client.get("/api/v1/bindings", headers={"Authorization": f"Bearer {access}"}).status_code == 200

        # 2. Refresh rotation + reuse detection revokes entire family!
        r_ref = client.post("/api/v1/auth/refresh", json={"refresh_token": refresh1})
        assert r_ref.status_code == 200
        refresh2 = r_ref.json()["refresh_token"]
        assert refresh2 != refresh1

        # Replaying refresh1 triggers reuse detection and revokes refresh2 as well!
        assert client.post("/api/v1/auth/refresh", json={"refresh_token": refresh1}).status_code == 401
        assert client.post("/api/v1/auth/refresh", json={"refresh_token": refresh2}).status_code == 401

        # 3. Password reset via SMTP revokes existing tokens and changes password
        assert client.post("/api/v1/auth/password-reset/request", json={"email": "captain@example.com"}).status_code == 200
        assert len(sent) == 2
        reset_line = next(line for line in sent[1][2].splitlines() if line.startswith("Password Reset Token:"))
        reset_tok = reset_line.split(":", 1)[1].strip()
        assert (
            client.post(
                "/api/v1/auth/password-reset/confirm",
                json={"token": reset_tok, "new_password": "BrandNewPassword999!"},
            ).status_code
            == 200
        )
        # Old access token invalidated by token_version bump
        assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {access}"}).status_code == 401
        # Login with new password works
        assert (
            client.post(
                "/api/v1/auth/login",
                json={"email": "captain@example.com", "password": "BrandNewPassword999!"},
            ).status_code
            == 200
        )
    finally:
        dbm.close()


def test_discord_oauth_link_merge_preserves_discord_bindings_and_single_default(tmp_path: Path) -> None:
    client, container, dbm = _build_test_app(tmp_path, registration_mode="guild_or_invite", with_smtp=False)
    try:
        # Existing Discord bot user already bound SatsumaCaptain on Discord with lang='en'
        discord_uid = "363790401582268416"
        container.repo.bind_account(
            discord_user_id=discord_uid, realm="na", account_id=5001, nickname="DiscordMain"
        )
        container.repo.set_user_language(discord_uid, "en")

        # User creates an email desktop account with an invite code and binds a second WoWS account
        inv = container.accounts.create_invite_code(admin_id="777000111", max_uses=1)
        reg = client.post(
            "/api/v1/auth/register",
            json={
                "email": "player@example.com",
                "password": "DesktopPassword123!",
                "invite_code": inv["code"],
            },
        )
        assert reg.status_code == 201
        assert reg.json()["account"]["is_approved"] is True

        login = client.post(
            "/api/v1/auth/login",
            json={"email": "player@example.com", "password": "DesktopPassword123!"},
        ).json()
        access = login["access_token"]
        acc_id = login["account"]["id"]

        # Bind an account under synthetic app:<id> BEFORE linking Discord
        container.repo.bind_account(
            discord_user_id=f"app:{acc_id}", realm="eu", account_id=9002, nickname="DesktopAlt"
        )
        container.repo.set_user_language(f"app:{acc_id}", "zh")

        # Start Discord OAuth2 link flow with PKCE
        verifier, challenge = _pkce_pair()
        start = client.post(
            "/api/v1/auth/discord/start",
            headers={"Authorization": f"Bearer {access}"},
            json={"purpose": "link", "code_challenge": challenge, "local_redirect_port": 54321},
        )
        assert start.status_code == 200
        state = start.json()["state"]

        # Mock Discord token + /users/@me + /users/@me/guilds
        with respx.mock:
            respx.post("https://discord.com/api/v10/oauth2/token").mock(
                return_value=httpx.Response(200, json={"access_token": "disc_tok"})
            )
            respx.get("https://discord.com/api/v10/users/@me").mock(
                return_value=httpx.Response(
                    200, json={"id": discord_uid, "username": "edward", "global_name": "Edward", "avatar": None}
                )
            )
            respx.get("https://discord.com/api/v10/users/@me/guilds").mock(
                return_value=httpx.Response(200, json=[{"id": "999000111"}])
            )
            cb = client.get(
                f"/api/v1/auth/discord/callback?code=fake_code&state={state}",
                follow_redirects=False,
            )
            assert cb.status_code == 302
            loc = cb.headers["location"]
            parsed = urlparse(loc)
            assert parsed.scheme == "http"
            assert parsed.hostname == "127.0.0.1"
            assert parsed.port == 54321
            ex_code = parse_qs(parsed.query)["exchange_code"][0]

        # Security check (C1): /callback MUST NOT mutate DB before /exchange with PKCE + Bearer!
        pre_ex = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {access}"}).json()
        assert pre_ex["account"]["discord_linked"] is False

        # /exchange for purpose="link" MUST fail without matching Bearer token (anti-CSRF)
        # Note: a failed /exchange burns the one-time exchange_code, so we verify that on a fresh link attempt first
        # and then verify the valid Bearer exchange commits the merge.
        v_bad, c_bad = _pkce_pair()
        start_bad = client.post(
            "/api/v1/auth/discord/start",
            headers={"Authorization": f"Bearer {access}"},
            json={"purpose": "link", "code_challenge": c_bad, "local_redirect_port": 54321},
        ).json()
        with respx.mock:
            respx.post("https://discord.com/api/v10/oauth2/token").mock(
                return_value=httpx.Response(200, json={"access_token": "disc_tok"})
            )
            respx.get("https://discord.com/api/v10/users/@me").mock(
                return_value=httpx.Response(
                    200, json={"id": discord_uid, "username": "edward", "global_name": "Edward", "avatar": None}
                )
            )
            respx.get("https://discord.com/api/v10/users/@me/guilds").mock(
                return_value=httpx.Response(200, json=[{"id": "999000111"}])
            )
            cb_bad = client.get(
                f"/api/v1/auth/discord/callback?code=fake_code&state={start_bad['state']}",
                follow_redirects=False,
            )
            ex_code_bad = parse_qs(urlparse(cb_bad.headers["location"]).query)["exchange_code"][0]

        ex_no_auth = client.post(
            "/api/v1/auth/discord/exchange",
            json={"exchange_code": ex_code_bad, "state": start_bad["state"], "code_verifier": v_bad},
        )
        assert ex_no_auth.status_code == 401
        assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {access}"}).json()["account"]["discord_linked"] is False

        ex = client.post(
            "/api/v1/auth/discord/exchange",
            headers={"Authorization": f"Bearer {access}"},
            json={"exchange_code": ex_code, "state": state, "code_verifier": verifier},
        )
        assert ex.status_code == 200
        new_access = ex.json()["access_token"]
        assert ex.json()["account"]["discord_linked"] is True

        # Verify BOTH bindings exist under discord_uid, strictly ONE is_default=1 (DiscordMain wins!),
        # language reconciled to Discord's 'en', and synthetic app:<id> rows deleted!
        me = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {new_access}"}).json()
        assert me["language"] == "en"
        bindings = me["bindings"]
        assert len(bindings) == 2
        defaults = [b for b in bindings if b["is_default"]]
        assert len(defaults) == 1
        assert defaults[0]["nickname"] == "DiscordMain"
        assert container.repo.list_bindings(f"app:{acc_id}") == []

        # Unlink Discord succeeds because password is set and email is verified; Discord bot still retains DiscordMain!
        un = client.post("/api/v1/auth/unlink-discord", headers={"Authorization": f"Bearer {new_access}"})
        assert un.status_code == 200
        assert un.json()["account"]["discord_linked"] is False
        assert container.repo.get_default_binding(discord_uid).nickname == "DiscordMain"  # type: ignore[union-attr]
        assert container.repo.get_default_binding(f"app:{acc_id}").nickname == "DiscordMain"  # type: ignore[union-attr]
    finally:
        dbm.close()


def test_security_audit_hardening_regressions(tmp_path: Path) -> None:
    sent: list[tuple[str, str, str]] = []
    client, container, dbm = _build_test_app(tmp_path, registration_mode="open", capture_emails=sent, with_smtp=True)
    try:
        # 1. Register -> resend verification email works -> verify -> login
        reg = client.post(
            "/api/v1/auth/register",
            json={"email": "secure@example.com", "password": "SecurePassword123!"},
        )
        assert reg.status_code == 201
        assert len(sent) == 1
        assert client.post("/api/v1/auth/verify-email/resend", json={"email": "secure@example.com"}).status_code == 200
        assert len(sent) == 2
        verify_tok = next(
            line.split(":", 1)[1].strip()
            for line in sent[-1][2].splitlines()
            if line.startswith("Verification Token:")
        )
        assert client.post("/api/v1/auth/verify-email", json={"token": verify_tok}).status_code == 200

        login = client.post(
            "/api/v1/auth/login",
            json={"email": "secure@example.com", "password": "SecurePassword123!"},
        )
        assert login.status_code == 200
        headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

        # 2. add-email MUST reject (409) when email/password is already configured (prevents takeover)
        overwrite = client.post(
            "/api/v1/auth/add-email",
            headers=headers,
            json={"email": "attacker@example.com", "password": "AttackerPassword123!"},
        )
        assert overwrite.status_code == 409

        # 3. Full-width Unicode email normalization shares the exact same login rate-limit bucket (limit=8)
        for i in range(8):
            variant = "ｓｅｃｕｒｅ@example.com" if i % 2 == 0 else "secure@example.com"
            r = client.post("/api/v1/auth/login", json={"email": variant, "password": "WrongPassword123!"})
            assert r.status_code == 401
        r_blocked = client.post(
            "/api/v1/auth/login",
            json={"email": "ＳＥＣＵＲＥ@example.com", "password": "SecurePassword123!"},
        )
        assert r_blocked.status_code == 429

        # 4. Dynamic admin derivation: removing discord_id from ADMIN_USER_IDS revokes admin immediately
        admin_acc = container.accounts.upsert_discord_account(
            discord_user_id="777000111",
            discord_username="boss",
            display_name="Boss",
            avatar_url="",
            is_approved=True,
            is_admin=True,
        )
        assert container.auth.is_effective_admin(admin_acc) is True
        container.settings.admin_user_ids = ""
        assert container.auth.is_effective_admin(admin_acc) is False

        # 5. Unlink Discord refused if email is not verified yet
        disc_only = container.accounts.upsert_discord_account(
            discord_user_id="888000222",
            discord_username="sailor",
            display_name="Sailor",
            avatar_url="",
            is_approved=True,
            is_admin=False,
        )
        disc_tok = container.auth.issue_access_token(disc_only)
        add_res = client.post(
            "/api/v1/auth/add-email",
            headers={"Authorization": f"Bearer {disc_tok}"},
            json={"email": "sailor@example.com", "password": "SailorPassword123!"},
        )
        assert add_res.status_code == 200
        # Re-issue token since add-email bumped token_version
        refreshed_disc = container.accounts.get_account_by_id(disc_only.id)
        assert refreshed_disc is not None
        disc_tok2 = container.auth.issue_access_token(refreshed_disc)
        unlink_unverified = client.post(
            "/api/v1/auth/unlink-discord",
            headers={"Authorization": f"Bearer {disc_tok2}"},
        )
        assert unlink_unverified.status_code == 400
    finally:
        dbm.close()


def test_personal_follows_and_cursor_battle_feed_and_ws_ticket(tmp_path: Path) -> None:
    client, container, dbm = _build_test_app(tmp_path, registration_mode="open", with_smtp=False)
    try:
        container.repo.upsert_ships(
            [ShipMeta(4178523856, "Satsuma", "萨摩", 11, "Battleship", "japan", False, True, "", "", "")]
        )
        client.post(
            "/api/v1/auth/register",
            json={"email": "feed@example.com", "password": "FeedPassword123!"},
        )
        tok = client.post(
            "/api/v1/auth/login",
            json={"email": "feed@example.com", "password": "FeedPassword123!"},
        ).json()["access_token"]
        headers = {"Authorization": f"Bearer {tok}"}

        acc = container.accounts.get_account_by_email("feed@example.com")
        assert acc is not None
        container.accounts.add_follow(acc.id, "na", 7001, "StarPlayer")

        # Seed two finalized solo matches
        for idx in range(2):
            container.repo.record_battle_and_coalesce(
                BattleRecordInput(
                    realm="na",
                    account_id=7001,
                    nickname="StarPlayer",
                    clan_tag="SQ8",
                    ship_id=4178523856,
                    ship_tier=11,
                    battle_type="pvp_solo",
                    battle_time=1700000000 + idx * 600,
                    battles_delta=1,
                    wins_delta=1,
                    survived_delta=1,
                    damage_delta=120000 + idx * 10000,
                    frags_delta=2,
                    xp_delta=2100,
                    spotting_delta=15000,
                    potential_delta=1200000,
                    planes_delta=3,
                    main_hits_delta=40,
                    main_shots_delta=120,
                    pr_value=1900.0,
                ),
                enqueue_jobs=False,
            )

        page1 = client.get("/api/v1/feed?limit=1", headers=headers).json()
        assert len(page1["items"]) == 1
        assert page1["items"][0]["records"][0]["ship_name"] == "萨摩"
        assert page1["next_cursor"] is not None

        page2 = client.get(f"/api/v1/feed?limit=1&before_group_id={page1['next_cursor']}", headers=headers).json()
        assert len(page2["items"]) == 1
        assert page2["items"][0]["id"] < page1["items"][0]["id"]

        # WebSocket ticket auth works via first frame (no query string JWT)
        ticket = client.post("/api/v1/ws/ticket", headers=headers).json()["ticket"]
        with client.websocket_connect("/api/v1/ws") as ws:
            ws.send_json({"type": "auth", "ticket": ticket})
            msg = ws.receive_json()
            assert msg["type"] == "auth.ok"
            ws.send_json({"type": "ping"})
            assert ws.receive_json()["type"] == "pong"
    finally:
        dbm.close()


def test_admin_console_endpoints_session_revocation_deletion_and_invites(tmp_path: Path) -> None:
    client, container, dbm = _build_test_app(tmp_path, registration_mode="open", with_smtp=False)
    try:
        # 0. /api/v1/meta uses dynamic backend version + api_version=1
        meta = client.get("/api/v1/meta").json()
        assert meta["api_version"] == 1
        assert meta["version"] != "0.4.0"

        # Seed two admins (777000111 and 777000222)
        container.settings.admin_user_ids = "777000111,777000222"
        admin1 = container.accounts.upsert_discord_account(
            discord_user_id="777000111",
            discord_username="admin1",
            display_name="AdminOne",
            avatar_url="",
            is_approved=True,
            is_admin=True,
        )
        admin2 = container.accounts.upsert_discord_account(
            discord_user_id="777000222",
            discord_username="admin2",
            display_name="AdminTwo",
            avatar_url="",
            is_approved=True,
            is_admin=True,
        )
        admin_headers = {"Authorization": f"Bearer {container.auth.issue_access_token(admin1)}"}
        admin2_headers = {"Authorization": f"Bearer {container.auth.issue_access_token(admin2)}"}

        # Admin cannot ban/unban/approve/unapprove/delete self OR another effective admin (H1 regression)
        assert (
            client.post(f"/api/v1/admin/accounts/{admin1.id}/active", headers=admin_headers, json={"active": False}).status_code
            == 403
        )
        assert (
            client.post(f"/api/v1/admin/accounts/{admin2.id}/active", headers=admin_headers, json={"active": False}).status_code
            == 403
        )
        assert (
            client.post(f"/api/v1/admin/accounts/{admin2.id}/active", headers=admin_headers, json={"active": True}).status_code
            == 403
        )
        assert (
            client.post(f"/api/v1/admin/accounts/{admin2.id}/approve", headers=admin_headers, json={"approved": False}).status_code
            == 403
        )
        assert (
            client.post(f"/api/v1/admin/accounts/{admin2.id}/approve", headers=admin_headers, json={"approved": True}).status_code
            == 403
        )
        assert client.delete(f"/api/v1/admin/accounts/{admin2.id}", headers=admin_headers).status_code == 403
        # Peer admin's token_version MUST NOT have been bumped by rejected calls
        assert client.get("/api/v1/auth/me", headers=admin2_headers).status_code == 200

        # Register normal user & sign in on two separate devices (Device A & Device B)
        client.post(
            "/api/v1/auth/register",
            json={"email": "dual@example.com", "password": "DualDevicePassword123!", "display_name": "DualUser"},
        )
        dev_a = client.post(
            "/api/v1/auth/login",
            json={"email": "dual@example.com", "password": "DualDevicePassword123!", "device_name": "Desktop A"},
        ).json()
        dev_b = client.post(
            "/api/v1/auth/login",
            json={"email": "dual@example.com", "password": "DualDevicePassword123!", "device_name": "Laptop B"},
        ).json()
        user_id = dev_a["account"]["id"]

        # Seed bindings, follows, and email token on user to test admin listing & explicit child cleanup
        container.repo.bind_account(discord_user_id=f"app:{user_id}", realm="na", account_id=8801, nickname="AppBound")
        container.accounts.add_follow(user_id, "na", 8802, "FollowedGuy")
        container.accounts.create_email_action_token(user_id, "verify_email", ttl_seconds=1800)

        # Rotate Device A's refresh token; verify old session_id still resolves its family!
        listing = client.get("/api/v1/admin/accounts?search=DualUser&auth_type=email", headers=admin_headers).json()
        assert listing["total"] == 1
        assert listing["stats"]["active_sessions"] >= 2
        row = listing["accounts"][0]
        assert row["auth_methods"] == ["email"]
        assert len(row["bindings"]) == 1 and row["bindings"][0]["nickname"] == "AppBound"
        assert row["active_sessions_count"] == 2
        sess_a = next(s for s in row["active_sessions"] if s["device_name"] == "Desktop A")
        old_sid_a = sess_a["session_id"]

        ref_a = client.post("/api/v1/auth/refresh", json={"refresh_token": dev_a["refresh_token"]}).json()
        access_a_new = ref_a["access_token"]
        access_b = dev_b["access_token"]

        # Non-admin user MUST be strictly blocked (403) by the backend on all admin routes
        user_b_headers = {"Authorization": f"Bearer {access_b}"}
        assert client.get("/api/v1/admin/accounts", headers=user_b_headers).status_code == 403
        assert client.get("/api/v1/admin/invites", headers=user_b_headers).status_code == 403
        assert client.get("/api/v1/admin/audit", headers=user_b_headers).status_code == 403
        assert client.post("/api/v1/admin/invites", headers=user_b_headers, json={"max_uses": 1}).status_code == 403

        # Connect Device A and Device B via WebSocket before revoking ONLY Device A
        ticket_a = client.post("/api/v1/ws/ticket", headers={"Authorization": f"Bearer {access_a_new}"}).json()["ticket"]
        ticket_b = client.post("/api/v1/ws/ticket", headers=user_b_headers).json()["ticket"]
        with client.websocket_connect("/api/v1/ws") as ws_a, client.websocket_connect("/api/v1/ws") as ws_b:
            ws_a.send_json({"type": "auth", "ticket": ticket_a})
            assert ws_a.receive_json()["type"] == "auth.ok"
            ws_b.send_json({"type": "auth", "ticket": ticket_b})
            assert ws_b.receive_json()["type"] == "auth.ok"

            # Revoke ONLY Device A using its pre-rotation session_id
            rev_res = client.delete(
                f"/api/v1/admin/accounts/{user_id}/sessions/{old_sid_a}",
                headers=admin_headers,
            )
            assert rev_res.status_code == 200

            # Device A's WS receives guaranteed account.revoked control frame and closes with 4401!
            rev_msg = ws_a.receive_json()
            assert rev_msg["type"] == "account.revoked"
            with pytest.raises(WebSocketDisconnect) as exc_info:
                ws_a.receive_json()
            assert exc_info.value.code == 4401

            # Device B's WS stays connected and responds to ping!
            ws_b.send_json({"type": "ping"})
            assert ws_b.receive_json()["type"] == "pong"

        # Device A HTTP is immediately locked out (401), while Device B stays authenticated (200)!
        assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {access_a_new}"}).status_code == 401
        assert client.get("/api/v1/auth/me", headers=user_b_headers).status_code == 200

        # Test since_date validation: UTC+1 day allowed (for UTC+8 users), UTC+2 rejected, >365d rejected
        today_utc = datetime.now(tz=UTC).date()
        plus_one = (today_utc + timedelta(days=1)).strftime("%Y-%m-%d")
        plus_two = (today_utc + timedelta(days=2)).strftime("%Y-%m-%d")
        # User has AppBound binding with no snapshots -> passes date validation and returns 404 (not 400!)
        r_plus1 = client.get(f"/api/v1/stats/recent?since_date={plus_one}", headers=user_b_headers)
        assert r_plus1.status_code == 404
        r_plus2 = client.get(f"/api/v1/stats/recent?since_date={plus_two}", headers=user_b_headers)
        assert r_plus2.status_code == 400
        assert r_plus2.json()["detail"] == "since_date_in_future"
        r_old = client.get("/api/v1/stats/recent?since_date=2020-01-01", headers=user_b_headers)
        assert r_old.status_code == 400
        assert r_old.json()["detail"] == "since_date_too_old"
        # Recent stats reach back at most 60 days (daily snapshot retention).
        d61 = (today_utc - timedelta(days=61)).strftime("%Y-%m-%d")
        d60 = (today_utc - timedelta(days=60)).strftime("%Y-%m-%d")
        r_61 = client.get(f"/api/v1/stats/recent?since_date={d61}", headers=user_b_headers)
        assert r_61.status_code == 400 and r_61.json()["detail"] == "since_date_too_old"
        assert client.get(f"/api/v1/stats/recent?since_date={d60}", headers=user_b_headers).status_code == 404
        # Older clients sending 90/365 days still get a (clamped) answer rather than a 422.
        assert client.get("/api/v1/stats/recent?days=365", headers=user_b_headers).status_code == 404

        # Create a Discord-linked user with real Discord bindings, then delete account:
        # verify ALL child rows are deleted while real Discord user_bindings survive!
        disc_uid = "555666777"
        container.repo.bind_account(
            discord_user_id=disc_uid,
            realm="eu",
            account_id=4401,
            nickname="KeepDiscordBotData",
            guild_id="guild-main",
            auto_post_channel_id="chan-main",
        )
        disc_user = container.accounts.upsert_discord_account(
            discord_user_id=disc_uid,
            discord_username="disc_member",
            display_name="DiscMember",
            avatar_url="",
            is_approved=True,
            is_admin=False,
        )
        container.accounts.add_follow(disc_user.id, "eu", 4402, "FollowEU")
        container.accounts.create_session(disc_user.id, device_name="PC")

        del_res = client.delete(f"/api/v1/admin/accounts/{disc_user.id}", headers=admin_headers)
        assert del_res.status_code == 200
        assert container.accounts.get_account_by_id(disc_user.id) is None
        assert dbm.db.query("SELECT COUNT(*) AS c FROM app_sessions WHERE account_id = ?", [disc_user.id])[0]["c"] == 0
        assert dbm.db.query("SELECT COUNT(*) AS c FROM app_follows WHERE app_account_id = ?", [disc_user.id])[0]["c"] == 0
        # Real Discord bot binding MUST still exist!
        kept = container.repo.get_default_binding(disc_uid)
        assert kept is not None and kept.nickname == "KeepDiscordBotData"
        # Guild-subscribed Discord-bot member counts as a verified guildmate for that guild!
        assert 4401 in container.accounts.get_verified_guildmate_account_ids("eu", default_guild_id="guild-main")
        assert 4401 not in container.accounts.get_verified_guildmate_account_ids("eu", default_guild_id="other-guild")
        # DM-only Discord binding (no tracked_subscriptions) does NOT spoof guildmate badge!
        container.repo.bind_account(discord_user_id="777111222", realm="eu", account_id=4404, nickname="DmOutsider")
        assert 4404 not in container.accounts.get_verified_guildmate_account_ids("eu")
        # And a banned/unapproved desktop account linked to a Discord ID is excluded
        container.repo.bind_account(
            discord_user_id="888999000",
            realm="eu",
            account_id=4403,
            nickname="UnapprovedDisc",
            guild_id="guild-main",
            auto_post_channel_id="chan-main",
        )
        container.accounts.upsert_discord_account(
            discord_user_id="888999000",
            discord_username="unapproved_disc",
            display_name="UnapprovedDisc",
            avatar_url="",
            is_approved=False,
            is_admin=False,
        )
        assert 4403 not in container.accounts.get_verified_guildmate_account_ids("eu", default_guild_id="guild-main")

        # Delete synthetic app:<user_id> user -> synthetic bindings cleaned too!
        assert client.delete(f"/api/v1/admin/accounts/{user_id}", headers=admin_headers).status_code == 200
        assert container.repo.list_bindings(f"app:{user_id}") == []
        assert dbm.db.query("SELECT COUNT(*) AS c FROM email_action_tokens WHERE account_id = ?", [user_id])[0]["c"] == 0
        # Late live-match write for deleted account must no-op (no orphaned rows)
        container.accounts.save_live_match(
            {
                "id": "orphan_match_123",
                "owner_account_id": user_id,
                "ingest_idempotency_key": "idem_orphan",
                "correlation_key": "corr_orphan",
                "realm": "na",
                "map_name": "North",
                "match_group": "pvp",
                "started_at": int(time.time()),
            }
        )
        assert dbm.db.query("SELECT COUNT(*) AS c FROM live_matches WHERE owner_account_id = ?", [user_id])[0]["c"] == 0

        # Invite lifecycle: never-expiring (ttl_hours=None), idempotent revoke, delete, and audit prefix check
        inv_res = client.post(
            "/api/v1/admin/invites",
            headers=admin_headers,
            json={"max_uses": 10, "ttl_hours": None},
        )
        assert inv_res.status_code == 200
        inv = inv_res.json()["invite"]
        assert inv["expires_at"] is None
        assert inv["status"] == "active"
        code = inv["code"]

        assert client.post(f"/api/v1/admin/invites/{code}/revoke", headers=admin_headers).json()["invite"]["status"] == "revoked"
        assert client.post(f"/api/v1/admin/invites/{code}/revoke", headers=admin_headers).status_code == 200
        assert client.delete(f"/api/v1/admin/invites/{code}", headers=admin_headers).status_code == 200
        assert client.delete(f"/api/v1/admin/invites/{code}", headers=admin_headers).status_code == 404

        audit = client.get("/api/v1/admin/audit?limit=50", headers=admin_headers).json()["logs"]
        actions = [entry["action"] for entry in audit]
        assert "admin_delete_account" in actions
        assert "admin_create_invite" in actions
        assert "admin_revoke_invite" in actions
        assert "admin_delete_invite" in actions
        # Ensure raw invite code is NEVER stored in audit details
        assert all(code not in str(entry["detail"]) for entry in audit)
    finally:
        dbm.close()


async def test_event_bus_revocation_never_evicted_under_queue_saturation() -> None:
    bus = EventBus(max_queue_size=4)
    async with bus.subscribe("acc_sat") as q:
        for i in range(10):
            bus.publish_to_account("acc_sat", {"type": "feed.battle_finalized", "seq": i})
        # Publish MORE distinct control frames than max_queue_size (6 > 4) while data queue is full
        for idx in range(6):
            bus.publish_to_account("acc_sat", {"type": "session.revoked", "family_id": f"fam_{idx}"})
        bus.publish_to_account("acc_sat", {"type": "account.revoked"})
        # Flood more normal events afterward
        for i in range(10, 20):
            bus.publish_to_account("acc_sat", {"type": "feed.battle_finalized", "seq": i})

        drained = []
        while not q.empty():
            drained.append(q.get_nowait())
        # ALL 7 distinct control frames survive in order ahead of the 4 newest data events
        assert drained[:6] == [{"type": "session.revoked", "family_id": f"fam_{idx}"} for idx in range(6)]
        assert drained[6] == {"type": "account.revoked"}
        assert drained[7:] == [{"type": "feed.battle_finalized", "seq": i} for i in range(16, 20)]


def test_replay_rating_v2_is_public_and_indexes_only_visible_players(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from test_replay_results import CLIENT_VERSION, _constants, _match_doc, _raw

    from wows_bot.services.replay_results import normalize_results

    client, container, dbm = _build_test_app(tmp_path)
    try:
        raw = _raw()
        constants = _constants()
        rows = normalize_results(raw, constants)["players"]
        uploader = next(row for row in rows if row["account_db_id"] == raw["accountDBID"])
        enemy, hidden_profile, packet_hidden, *_ = [
            row for row in rows if row["team_id"] != uploader["team_id"]
        ]
        ship_id = uploader["ship_id"]
        container.repo.upsert_ships([
            ShipMeta(ship_id, "Replay Ship", "测试舰", 10, "Destroyer", "japan", False, False, "", "", ""),
        ])
        baselines = Mock(return_value={
            "snapshot_id": 7,
            "ship_raw_xp": {ship_id: {"median": 1000.0, "sample_battles": 60}},
            "k_class": {"Destroyer": 1.1},
        })
        monkeypatch.setattr(container.repo, "get_active_rating_baselines", baselines)
        hidden_idx = constants["CLIENT_PUBLIC_RESULTS_INDICES"]["is_hidden"]
        account_idx = constants["CLIENT_PUBLIC_RESULTS_INDICES"]["account_db_id"]
        for row in raw["playersPublicInfo"].values():
            if row[account_idx] == packet_hidden["account_db_id"]:
                row[hidden_idx] = 1

        owner = container.accounts.create_email_account(
            email="score@example.com", password_hash="h", display_name="Score", is_approved=True,
            email_verified=True,
        )
        container.repo.bind_account(
            discord_user_id=owner.binding_owner_id, realm="na", account_id=uploader["account_db_id"],
            nickname=uploader["name"],
        )
        container.accounts.save_live_match(_match_doc(owner.id, "score", uploader, rows, hidden_profile["name"]))
        headers = {"Authorization": f"Bearer {container.auth.issue_access_token(owner)}"}
        path = "/api/v1/radar/matches/score"
        body = {"client_version": CLIENT_VERSION, "results": raw}

        ticket = client.post("/api/v1/ws/ticket", headers=headers).json()["ticket"]
        with client.websocket_connect("/api/v1/ws") as ws:
            ws.send_json({"type": "auth", "ticket": ticket})
            assert ws.receive_json()["type"] == "auth.ok"
            uploaded = client.post(f"{path}/replay-results", headers=headers, json=body)
            assert uploaded.status_code == 200, uploaded.text
            posted = uploaded.json()["match"]
            broadcast = ws.receive_json()
            assert broadcast["type"] == "postgame.updated"
            assert broadcast["match"]["players"] == posted["players"]

        fetched = client.get(path, headers=headers).json()["match"]
        assert fetched["players"] == posted["players"]
        assert fetched["rating_model_version"] == "v2"
        match_context = fetched["coverage"]["match_context"]
        assert match_context["lobby_median_raw_xp"] > 0
        assert match_context["rating_model_version"] == "v2"
        assert match_context["match_top_tier"] == 10
        assert match_context["baseline_snapshot_id"] == 7
        baselines.assert_called_once_with(model_version="v2", mode="pvp")

        by_name = {p["nickname"]: p for p in fetched["players"]}
        self_row = by_name[uploader["name"]]
        assert self_row["actual_base_xp"] == uploader["xp"]
        assert self_row["actual_raw_xp"] == uploader["raw_xp"]
        assert self_row["actual_capture_points"] == uploader["cp_capture_points"]
        assert self_row["actual_pr"] == self_row["actual_classic_pr"] > 0
        assert self_row["actual_impact_pr"] > 0
        assert 0 <= self_row["actual_rating"] <= 10
        assert self_row["signal_tier"] == "replay_verified"
        assert any(f["key"] == "X" for f in self_row["actual_breakdown"]["factors"])
        assert self_row["actual_breakdown"]["xp_alpha"] == 0.5
        assert self_row["actual_breakdown"]["k_class"] == 1.1
        assert "earned_xp" in self_row
        assert "earned_credits" not in by_name[enemy["name"]]
        assert "earned_xp" not in by_name[enemy["name"]]

        assert client.post(f"{path}/replay-results", headers=headers, json=body).status_code == 200
        scores = container.accounts.get_player_match_scores("na", uploader["account_db_id"])
        assert len(scores) == 1
        assert scores[0]["actual_impact_pr"] == self_row["actual_impact_pr"]
        assert scores[0]["actual_base_xp"] == self_row["actual_base_xp"]
        assert scores[0]["snapshot_id"] == 7
        assert "earned_xp" not in scores[0]
        assert container.accounts.get_player_match_scores("na", enemy["account_db_id"])
        assert container.accounts.get_player_match_scores("na", hidden_profile["account_db_id"]) == []
        assert container.accounts.get_player_match_scores("na", packet_hidden["account_db_id"]) == []
    finally:
        dbm.close()


def test_stats_parity_v2_contract(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    client, container, dbm = _build_test_app(tmp_path)
    try:
        owner = container.accounts.create_email_account(
            email="parity@example.com", password_hash="h", display_name="Parity", is_approved=True,
            email_verified=True,
        )
        sid, fallback_sid, unknown_sid = 4178523856, 4178524144, 99
        aid = 7001
        container.repo.bind_account(
            discord_user_id=owner.binding_owner_id, realm="na", account_id=aid, nickname="StarPlayer",
        )
        container.repo.upsert_ships([
            ShipMeta(sid, "Satsuma", "萨摩", 11, "Battleship", "japan", False, True, "", "", ""),
            ShipMeta(fallback_sid, "Maine", "缅因", 11, "Battleship", "usa", False, True, "", "", ""),
        ])
        now = int(time.time())
        container.repo.upsert_pr_expected_snapshot(
            {sid: ExpectedShipValues(sid, 100_000, 1.0, 50.0)}, fetched_at=now, is_fallback=True,
        )
        live_stats = {
            "battles": 11, "wins": 6, "damage_dealt": 1_450_000, "frags": 15,
            "survived_battles": 6, "xp": 12_000, "damage_scouting": 240_000, "art_agro": 15_000_000,
            "capture_points": 120, "dropped_capture_points": 60,
        }
        unseeded = {"battles": 2, "wins": 1, "damage_dealt": 120_000, "frags": 2}
        daily_date = (datetime.now(tz=UTC) - timedelta(days=7)).date().isoformat()
        container.repo.save_ship_snapshots(
            "na", aid,
            {sid: {"pvp": {"battles": 10, "wins": 5, "damage_dealt": 1_200_000, "frags": 12}}},
            last_battle_time=now - 600, daily_snapshot_date=daily_date,
        )
        wg = container.queries.wg
        monkeypatch.setattr(wg, "get_accounts_info_batch", AsyncMock(return_value={
            aid: {"account_id": aid, "nickname": "StarPlayer", "last_battle_time": now},
        }))
        monkeypatch.setattr(wg, "get_account_clan", AsyncMock(return_value=None))

        async def fetch_ships(_realm, _aid, *, ship_id=None, **_kwargs):
            return [
                {"ship_id": ship, "pvp": bucket}
                for ship, bucket in [(sid, live_stats), (fallback_sid, unseeded), (unknown_sid, unseeded)]
                if ship_id is None or ship == ship_id
            ]

        monkeypatch.setattr(wg, "get_account_ships_stats", fetch_ships)
        for battles, battle_time in [(2, now - 600), (1, now)]:
            container.repo.record_battle_and_coalesce(
                BattleRecordInput(
                    realm="na", account_id=aid, nickname="StarPlayer", clan_tag=None,
                    ship_id=sid, ship_tier=11, battle_type="pvp_solo", battle_time=battle_time,
                    battles_delta=battles, wins_delta=1, survived_delta=1, damage_delta=250_000,
                    frags_delta=3, xp_delta=2100, spotting_delta=15_000, potential_delta=1_200_000,
                    planes_delta=3, main_hits_delta=40, main_shots_delta=120, pr_value=1900,
                ),
                enqueue_jobs=False,
            )

        score = {
            "realm": "na", "roster_key": "roster", "arena_unique_id": 1, "account_id": aid,
            "played_at": now + 30, "ship_id": sid, "ship_type": "Battleship", "tier": 11,
            "signal_tier": "replay_verified", "actual_base_xp": 1450, "actual_impact_pr": 2010,
            "actual_rating_v2": 8.55, "short_game": True,
        }
        container.accounts.upsert_player_match_scores([score])
        headers = {"Authorization": f"Bearer {container.auth.issue_access_token(owner)}"}

        def get_stats(path):
            response = client.get(f"/api/v1/stats/{path}", headers=headers)
            assert response.status_code == 200, response.text
            return response.json()

        overview = get_stats("overview")
        ship = get_stats("ship?ship_query=Satsuma")
        recent = get_stats("recent")
        for view, stats in ((overview, overview["pvp"]), (ship, ship["pvp"]), (recent, recent["summary"])):
            assert stats["pr_int"] == stats["pr"] > 0
            assert isinstance(stats["ship_norm_pr"], int)
            assert 0 <= stats["impact_rating"] <= 10
            assert stats["impact_rating_color"]
            assert view["pr_provenance"]["source"] == "wows_numbers"
            assert view["pr_provenance"]["fetched_at"] == now
            assert view["pr_provenance"]["is_fallback"] is True
            assert view["replay_impact"]["replay_battles"] == 1
            assert view["replay_impact"]["provisional"] is True
            assert 0 <= view["replay_impact"]["impact_rating"] <= 10
            assert view["replay_impact"]["impact_color"]
        assert overview["pr_provenance"] == {
            "source": "wows_numbers", "fetched_at": now, "is_fallback": True, "total_ships": 3,
            "exact_ships": 1, "fallback_ships": 1, "unrated_ships": 1,
            "covered_battles": 13, "total_battles": 15,
        }
        assert overview["class_summary"][0]["ship_norm_pr"] == overview["pvp"]["ship_norm_pr"]
        weighted_top = round(
            sum(s["impact_rating"] * s["battles"] for s in overview["top_ships"])
            / sum(s["battles"] for s in overview["top_ships"]),
            2,
        )
        assert overview["pvp"]["impact_rating"] == pytest.approx(weighted_top, abs=0.01)
        assert all(s["impact_rating"] is not None for s in overview["top_ships"])
        assert ship["pvp"]["impact_pr"] > 0
        assert ship["pvp"]["expected_source"] == "wows_numbers_exact"
        assert recent["pr_provenance"]["covered_battles"] == 3

        last = get_stats("last")["records"][0]
        assert last["signal_tier"] == "replay_verified"
        assert last["base_xp"] == score["actual_base_xp"]
        assert last["impact_pr"] == score["actual_impact_pr"]
        assert last["impact_rating"] == score["actual_rating_v2"]
        assert last["classic_pr"] > 0
        assert last["pr_value"] == 1900
        assert last["potential_delta"] == 1_200_000
        feed = get_stats("feed")["items"]
        assert feed[0]["records"][0] == last
        diluted = feed[1]["records"][0]
        assert diluted["signal_tier"] == "api_diluted"
        assert diluted["classic_pr"] > 0 and diluted["impact_pr"] > 0
        assert 0 <= diluted["impact_rating"] <= 10

        # A second candidate leaves the WG observation intact.
        container.accounts.upsert_player_match_scores([{**score, "arena_unique_id": 2}])
        exact = get_stats("last")["records"][0]
        assert exact["signal_tier"] == "api_exact"
        assert "base_xp" not in exact

        params = "rank?realm=na&ship_query=Satsuma"
        assert get_stats(params)["pr_source_label"] == "wows_numbers"
        monkeypatch.setattr(
            container.queries.yuyuko_rank, "fetch_ship_rank", AsyncMock(return_value=[{"pr": 2000}]),
        )
        rank = get_stats(params)
        assert rank["is_global"] is True
        assert rank["pr_source_label"] == rank["entries"][0]["pr_source_label"] == "yuyuko"
    finally:
        dbm.close()
