"""Tests for TokenCipher, DB schema v7, WG OpenID flows, ownership isolation, keep-alive, and Discord gates."""

from __future__ import annotations

import base64
import hashlib
import sqlite3
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from urllib.parse import parse_qs, urlparse

import discord
import httpx
import pytest
import respx
from fastapi.testclient import TestClient

from wows_bot.api.app import ApiContainer, create_api_app
from wows_bot.bot.discord_bot import WoWSDiscordBot
from wows_bot.clients.wg_api import WGApiClient, WGApiError
from wows_bot.clients.yuyuko_rank import YuyukoRankClient
from wows_bot.config import Settings
from wows_bot.db.accounts_repo import AccountsRepository
from wows_bot.db.repository import Repository
from wows_bot.db.schema import (
    MIGRATION_V1_SQL,
    MIGRATION_V2_SQL,
    MIGRATION_V3_SQL,
    MIGRATION_V4_SQL,
    MIGRATION_V5_SQL,
    MIGRATION_V6_SQL,
    SCHEMA_VERSION,
    DatabaseManager,
)
from wows_bot.db.wg_auth_repo import WgAuthRepository
from wows_bot.i18n import I18n
from wows_bot.services.auth import AuthService
from wows_bot.services.events import EventBus
from wows_bot.services.festive.service import FestiveService
from wows_bot.services.mailer import MailerService
from wows_bot.services.queries import QueryService
from wows_bot.services.radar import RadarService
from wows_bot.services.token_crypto import (
    TokenCipher,
    TokenCryptoError,
    TokenUndecryptableError,
    snapshot_aad,
    token_aad,
)
from wows_bot.services.wg_auth import WgAuthError, WgAuthService

TEST_KEY_1 = base64.urlsafe_b64encode(bytes(range(32))).decode("ascii")
TEST_KEY_2 = base64.urlsafe_b64encode(bytes(range(32, 64))).decode("ascii")


def _pkce_pair() -> tuple[str, str]:
    verifier = "v" * 48
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


def _make_settings(
    tmp_path: Path,
    *,
    wg_auth_origin: str = "prod",
    wg_token_keys: str | None = None,
    wg_openid_enabled: bool = True,
    registration_mode: str = "open",
) -> Settings:
    return Settings(
        db_path=tmp_path / "wg_test.db",
        api_enabled=True,
        jwt_secret="test-secret-at-least-32-chars-long-for-hmac",
        registration_mode=registration_mode,  # type: ignore[arg-type]
        default_guild_id="999000111",
        admin_user_ids="777000111",
        api_public_url="https://stats.example.com",
        wg_application_id="test_wg_app_id",
        wg_openid_enabled=wg_openid_enabled,
        wg_token_keys=wg_token_keys if wg_token_keys is not None else f"k1:{TEST_KEY_1}",
        wg_auth_origin=wg_auth_origin,  # type: ignore[arg-type]
        wg_auth_maintenance_enabled=True,
    )


def _build_wg_app(tmp_path: Path, *, origin: str = "prod") -> tuple[TestClient, ApiContainer, DatabaseManager]:
    settings = _make_settings(tmp_path, wg_auth_origin=origin)
    dbm = DatabaseManager(settings.db_path).open()
    repo = Repository(dbm)
    accounts = AccountsRepository(dbm)
    wg_repo = WgAuthRepository(dbm)
    wg = WGApiClient(settings.wg_application_id, rate_per_sec=200.0)
    yuyuko = YuyukoRankClient("https://example.invalid", enabled=False)
    queries = QueryService(repo, wg, yuyuko)
    events = EventBus()
    mailer = MailerService(settings, send_hook=None)
    auth = AuthService(settings, accounts, mailer)
    radar = RadarService(repo, accounts, wg, events)
    wg_auth = WgAuthService(settings, wg_repo, wg, events=events)
    festive = FestiveService(repo, wg, wg_auth)
    container = ApiContainer(
        settings=settings,
        repo=repo,
        accounts=accounts,
        auth=auth,
        queries=queries,
        radar=radar,
        events=events,
        wg_auth=wg_auth,
        festive=festive,
    )
    app = create_api_app(container)
    return TestClient(app), container, dbm


# ---------------------------------------------------------------------------
# 1. TokenCipher AES-256-GCM + AAD + Multi-Key Rotation
# ---------------------------------------------------------------------------
def test_token_cipher_aad_and_key_rotation() -> None:
    c1 = TokenCipher.from_env_string(f"k1:{TEST_KEY_1}")
    aad = token_aad("row-1", "na", 1049454182)
    kid, ct = c1.encrypt_str("secret_wg_token_value", aad=aad)
    assert kid == "k1"
    assert c1.decrypt_str(kid, ct, aad=aad) == "secret_wg_token_value"

    # Wrong AAD must fail decryption
    with pytest.raises(TokenUndecryptableError):
        c1.decrypt_str(kid, ct, aad=token_aad("row-1", "eu", 1049454182))

    # Multi-key rotation: active key k2 can still decrypt k1 and re-encrypt as k2
    c2 = TokenCipher.from_env_string(f"k2:{TEST_KEY_2},k1:{TEST_KEY_1}")
    assert c2.primary_kid == "k2"
    assert c2.decrypt_str(kid, ct, aad=aad) == "secret_wg_token_value"
    kid2, ct2 = c2.encrypt_str("secret_wg_token_value", aad=aad)
    assert kid2 == "k2"
    assert c2.decrypt_str(kid2, ct2, aad=aad) == "secret_wg_token_value"

    # Unknown kid raises TokenUndecryptableError
    c_only_k2 = TokenCipher.from_env_string(f"k2:{TEST_KEY_2}")
    with pytest.raises(TokenUndecryptableError):
        c_only_k2.decrypt_str("k1", ct, aad=aad)

    # Invalid key length fails fast
    with pytest.raises(TokenCryptoError):
        TokenCipher.from_env_string("bad:dG9vc2hvcnQ=")


# ---------------------------------------------------------------------------
# 2. Schema v6 -> v7 additive migration
# ---------------------------------------------------------------------------
def test_schema_v6_to_v7_migration(tmp_path: Path) -> None:
    db_path = tmp_path / "v6.db"
    conn = sqlite3.connect(str(db_path))
    for stmt in (
        *MIGRATION_V1_SQL,
        *MIGRATION_V2_SQL,
        *MIGRATION_V3_SQL,
        *MIGRATION_V4_SQL,
        *MIGRATION_V5_SQL,
        *MIGRATION_V6_SQL,
    ):
        conn.execute(stmt)
    now = int(time.time())
    conn.execute(
        "INSERT INTO user_bindings (discord_user_id, realm, account_id, nickname, is_default, created_at, updated_at) "
        "VALUES ('555000', 'na', 4242, 'KeepMe', 1, ?, ?)",
        (now, now),
    )
    conn.execute("PRAGMA user_version = 6")
    conn.commit()
    conn.close()

    dbm = DatabaseManager(db_path).open()
    try:
        assert SCHEMA_VERSION == 16
        ver_rows = dbm.db.query("PRAGMA user_version")
        assert int(ver_rows[0]["user_version"]) == 16
        tables = {
            r["name"]
            for r in dbm.db.query("SELECT name FROM sqlite_master WHERE type='table'")
        }
        assert {
            "wg_authorizations",
            "wg_private_snapshots",
            "wg_origin_authorizations",
            "wg_origin_private_snapshots",
            "encyclopedia_ship_tags",
            "user_festive_preferences",
            "wg_account_stats_cache",
        }.issubset(tables)
        repo = Repository(dbm)
        b = repo.get_default_binding("555000")
        assert b is not None and b.nickname == "KeepMe"
    finally:
        dbm.close()


# ---------------------------------------------------------------------------
# 3. Link / Unlink / Relink Ownership Isolation & Admin Delete
# ---------------------------------------------------------------------------
def test_link_unlink_relink_owner_isolation(tmp_path: Path) -> None:
    dbm = DatabaseManager(tmp_path / "iso.db").open()
    try:
        accounts = AccountsRepository(dbm)
        wg_repo = WgAuthRepository(dbm)

        acc_a = accounts.create_email_account(
            email="a@example.com",
            password_hash="hash_a",
            display_name="UserA",
            email_verified=True,
            is_approved=True,
        )
        acc_b = accounts.create_email_account(
            email="b@example.com",
            password_hash="hash_b",
            display_name="UserB",
            email_verified=True,
            is_approved=True,
        )

        # UserA authorizes WG port while email-only -> stored under app:<acc_a.id>
        wg_repo.upsert_authorization(
            row_id="auth-row-1",
            origin="prod",
            wg_application_id_hash="h1",
            realm="na",
            wg_account_id=10001,
            nickname="SailorA",
            owner_key=f"app:{acc_a.id}",
            token_kid="k1",
            token_ct="ct1",
            token_expires_at=int(time.time()) + 864000,
        )
        wg_repo.set_preferred_currency(f"app:{acc_a.id}", "JPY")

        # UserA links Discord D1 -> owner_key & currency re-keyed transactionally to D1
        accounts.link_discord_account(
            app_account_id=acc_a.id,
            discord_user_id="D1",
            discord_username="DiscordOne",
            avatar_url="",
        )
        assert wg_repo.get_for_owner("D1", "na", 10001) is not None
        assert wg_repo.get_for_owner(f"app:{acc_a.id}", "na", 10001) is None
        assert wg_repo.get_preferred_currency("D1")[0] == "JPY"

        # UserA unlinks Discord D1 -> WG auth stays on D1; email-only UserA can no longer read it!
        accounts.unlink_discord_account(acc_a.id)
        assert wg_repo.get_for_owner(f"app:{acc_a.id}", "na", 10001) is None
        assert wg_repo.get_for_owner("D1", "na", 10001) is not None

        # UserB (never linked to D1) cannot see D1's auth
        assert wg_repo.get_for_owner(f"app:{acc_b.id}", "na", 10001) is None

        # Admin deleting an account linked to D1 preserves D1's Discord-owned WG auth,
        # while deleting an unlinked email account cleans up its app:<id> WG auth.
        wg_repo.upsert_authorization(
            row_id="auth-row-b",
            origin="prod",
            wg_application_id_hash="h1",
            realm="eu",
            wg_account_id=20002,
            nickname="SailorB",
            owner_key=f"app:{acc_b.id}",
            token_kid="k1",
            token_ct="ct2",
            token_expires_at=int(time.time()) + 864000,
        )
        accounts.delete_account_admin(acc_b.id, admin_actor="admin")
        assert wg_repo.get_by_wg_account("eu", 20002) is None
        assert wg_repo.get_for_owner("D1", "na", 10001) is not None
    finally:
        dbm.close()


# ---------------------------------------------------------------------------
# 4. WG API 407 INVALID_ACCESS_TOKEN must NEVER retry; REQUEST_LIMIT_EXCEEDED retries
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_wg_api_407_retry_semantics() -> None:
    wg = WGApiClient("test_key", rate_per_sec=200.0)
    try:
        with respx.mock(assert_all_called=True) as mock:
            invalid_route = mock.post("https://api.worldoftanks.com/wot/auth/prolongate/").mock(
                return_value=httpx.Response(
                    200,
                    json={"status": "error", "error": {"code": 407, "message": "INVALID_ACCESS_TOKEN"}},
                )
            )
            with pytest.raises(WGApiError) as exc_info:
                await wg.auth_prolongate("na", "dead_token", int(time.time()) + 1000)
            assert exc_info.value.code == 407
            assert exc_info.value.wg_message == "INVALID_ACCESS_TOKEN"
            assert invalid_route.call_count == 1  # Never retried!

        with respx.mock(assert_all_called=True) as mock:
            # Non-idempotent auth_prolongate MUST NOT retry even on REQUEST_LIMIT_EXCEEDED (M2)
            prolong_limit = mock.post("https://api.worldoftanks.com/wot/auth/prolongate/").mock(
                return_value=httpx.Response(
                    200,
                    json={"status": "error", "error": {"code": 407, "message": "REQUEST_LIMIT_EXCEEDED"}},
                )
            )
            with pytest.raises(WGApiError) as exc_lim:
                await wg.auth_prolongate("na", "good_token", 9999999999)
            assert exc_lim.value.wg_message == "REQUEST_LIMIT_EXCEEDED"
            assert prolong_limit.call_count == 1

        with respx.mock(assert_all_called=True) as mock:
            # Idempotent get_account_private DOES retry on REQUEST_LIMIT_EXCEEDED
            priv_route = mock.post("https://api.worldofwarships.com/wows/account/info/").mock(
                side_effect=[
                    httpx.Response(
                        200,
                        json={"status": "error", "error": {"code": 407, "message": "REQUEST_LIMIT_EXCEEDED"}},
                    ),
                    httpx.Response(
                        200,
                        json={"status": "ok", "data": {"123": {"nickname": "Cap", "private": {"port": [1]}}}},
                    ),
                ]
            )
            info = await wg.get_account_private("na", 123, "good_token")
            assert info is not None and info["nickname"] == "Cap"
            assert priv_route.call_count == 2
    finally:
        await wg.aclose()


# ---------------------------------------------------------------------------
# 5. Desktop PKCE Flow + Discord DM Cookie/Consent Flow + Staging Isolation
# ---------------------------------------------------------------------------
def test_desktop_and_discord_wg_openid_flows_and_staging_guard(tmp_path: Path) -> None:
    client, container, dbm = _build_wg_app(tmp_path, origin="prod")
    try:
        # Register & login desktop user
        reg = client.post(
            "/api/v1/auth/register",
            json={"email": "captain@example.com", "password": "strongpassword123", "display_name": "Cap"},
        )
        assert reg.status_code in (200, 201)
        login = client.post(
            "/api/v1/auth/login",
            json={"email": "captain@example.com", "password": "strongpassword123"},
        )
        assert login.status_code == 200
        headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

        # Check /meta exposes wg_openid_enabled
        meta = client.get("/api/v1/meta")
        assert meta.status_code == 200
        assert meta.json()["wg_openid_enabled"] is True

        verifier, challenge = _pkce_pair()
        with respx.mock(assert_all_called=True) as mock:
            na_login_route = mock.post("https://api.worldoftanks.com/wot/auth/login/").mock(
                return_value=httpx.Response(
                    200,
                    json={
                        "status": "ok",
                        "data": {
                            "location": "https://na.wargaming.net/id/openid/?openid.mode=checkid_setup&openid.ns=http%3A%2F%2Fspecs.openid.net%2Fauth%2F2.0",
                        },
                    },
                )
            )
            start = client.post(
                "/api/v1/wg-auth/start",
                headers=headers,
                json={"realm": "na", "code_challenge": challenge, "local_redirect_port": 54321},
            )
            assert start.status_code == 200
            state = start.json()["state"]
            auth_url = start.json()["authorize_url"]
            assert auth_url.startswith("https://na.wargaming.net/id/openid/")
            assert container.settings.wg_application_id not in auth_url
            login_req_body = parse_qs(na_login_route.calls[0].request.content.decode("utf-8"))
            assert login_req_body["nofollow"] == ["1"]
            assert login_req_body["redirect_uri"][0].endswith(f"/api/v1/wg-auth/callback/{state}")

            mock.post("https://api.worldoftanks.com/wot/auth/prolongate/").mock(
                return_value=httpx.Response(
                    200,
                    json={
                        "status": "ok",
                        "data": {
                            "access_token": "ROTATED_SERVER_TOKEN",
                            "account_id": 1049454182,
                            "expires_at": int(time.time()) + 14 * 86400,
                        },
                    },
                )
            )
            mock.post("https://api.worldofwarships.com/wows/account/info/").mock(
                return_value=httpx.Response(
                    200,
                    json={
                        "status": "ok",
                        "data": {
                            "1049454182": {
                                "nickname": "AdmiralTest",
                                "private": {
                                    "port": [101, 102, 103],
                                    "gold": 12500,
                                    "credits": 50000000,
                                    "free_xp": 450000,
                                },
                            }
                        },
                    },
                )
            )
            cb = client.get(
                f"/api/v1/wg-auth/callback/{state}",
                params={
                    "status": "ok",
                    "access_token": "URL_QUERY_TOKEN_MUST_NOT_BE_STORED",
                    "account_id": "1049454182",
                    "nickname": "AdmiralTest",
                    "expires_at": str(int(time.time()) + 14 * 86400),
                },
                follow_redirects=False,
            )
            assert cb.status_code == 303
            loc = urlparse(cb.headers["location"])
            assert loc.hostname == "127.0.0.1" and loc.port == 54321
            qs = parse_qs(loc.query)
            exchange_code = qs["exchange_code"][0]
            cb_state = qs["state"][0]
            assert cb_state == state

            # Callback MUST NOT have written to SQLite yet!
            assert container.wg_auth is not None
            assert container.wg_auth.repo.get_by_wg_account("na", 1049454182) is None

            # Valid PKCE exchange commits rotated token + snapshot + verified binding
            ex = client.post(
                "/api/v1/wg-auth/exchange",
                headers=headers,
                json={
                    "exchange_code": exchange_code,
                    "state": state,
                    "code_verifier": verifier,
                    "bind": True,
                    "make_default": True,
                },
            )
            assert ex.status_code == 200
            body = ex.json()
            assert body["account_id"] == 1049454182
            assert body["status"] == "active"

            # Replaying the consumed exchange_code fails with 401
            replay = client.post(
                "/api/v1/wg-auth/exchange",
                headers=headers,
                json={"exchange_code": exchange_code, "state": state, "code_verifier": verifier},
            )
            assert replay.status_code == 401

            # Separate flow: wrong PKCE verifier fails with 401 and consumes the exchange code
            start2 = client.post(
                "/api/v1/wg-auth/start",
                headers=headers,
                json={"realm": "na", "code_challenge": challenge, "local_redirect_port": 54321},
            )
            state2 = start2.json()["state"]
            cb2 = client.get(
                f"/api/v1/wg-auth/callback/{state2}",
                params={
                    "status": "ok",
                    "access_token": "URL_TOK_2",
                    "account_id": "1049454182",
                    "nickname": "AdmiralTest",
                },
                follow_redirects=False,
            )
            ex_code2 = parse_qs(urlparse(cb2.headers["location"]).query)["exchange_code"][0]
            bad_ex = client.post(
                "/api/v1/wg-auth/exchange",
                headers=headers,
                json={"exchange_code": ex_code2, "state": state2, "code_verifier": "x" * 48},
            )
            assert bad_ex.status_code == 401

            row = container.wg_auth.repo.get_by_wg_account("na", 1049454182)
            assert row is not None
            assert row.origin == "prod"
            # Verify stored ciphertext decrypts to ROTATED token, never the URL query token
            decrypted = container.wg_auth.cipher.decrypt_str(  # type: ignore[union-attr]
                row.token_kid, row.token_ct, aad=token_aad(row.id, row.realm, row.wg_account_id)
            )
            assert decrypted == "ROTATED_SERVER_TOKEN"

        # Staging instance sharing the SAME DB is origin-isolated: does NOT see prod's row
        # (no false undecryptable status) and revoking on staging cannot touch prod's row.
        staging_settings = _make_settings(tmp_path, wg_auth_origin="staging")
        staging_wg = WGApiClient("test_wg_app_id", rate_per_sec=200.0)
        staging_svc = WgAuthService(staging_settings, WgAuthRepository(dbm), staging_wg)
        acc = container.accounts.get_account_by_email("captain@example.com")
        assert acc is not None
        listed = staging_svc.list_authorizations(owner_key=acc.binding_owner_id, fallback_owner_key=None)
        assert listed == []
        with pytest.raises(WgAuthError) as rev_err:
            import asyncio

            asyncio.run(
                staging_svc.revoke_authorization(
                    owner_key=acc.binding_owner_id,
                    fallback_owner_key=None,
                    realm="na",
                    wg_account_id=1049454182,
                    audit_actor_id="test",
                )
            )
        assert rev_err.value.status_code == 404
        assert rev_err.value.code == "wg_authorization_not_found"
        # Prod row remains completely untouched!
        assert container.wg_auth.repo.get_by_wg_account("na", 1049454182) is not None

        # Discord DM ticket flow (anti-phishing H1): GET is non-mutating, POST /go sets wgflow cookie,
        # callback enforces cookie & emits a post-login confirm code requiring in-Discord `wws wgauth confirm <CODE>`
        ticket, _, _ = container.wg_auth.create_discord_ticket(
            discord_user_id="888111", discord_username="Sailor#1", realm="eu"
        )
        landing1 = client.get(f"/api/v1/wg-auth/discord/{ticket}")
        landing2 = client.get(f"/api/v1/wg-auth/discord/{ticket}")  # Unfurler second GET still works
        assert landing1.status_code == 200 and landing2.status_code == 200
        assert "wws wgauth confirm" in landing1.text

        with respx.mock(assert_all_called=True) as d_mock:
            eu_login_route = d_mock.post("https://api.worldoftanks.eu/wot/auth/login/").mock(
                return_value=httpx.Response(
                    200,
                    json={
                        "status": "ok",
                        "data": {
                            "location": "https://eu.wargaming.net/id/openid/?openid.mode=checkid_setup",
                        },
                    },
                )
            )
            go = client.post(f"/api/v1/wg-auth/discord/{ticket}/go", follow_redirects=False)
            assert go.status_code == 303
            assert "wgflow" in go.cookies
            assert go.headers["location"].startswith("https://eu.wargaming.net/id/openid/")
            assert container.settings.wg_application_id not in go.headers["location"]
            eu_body = parse_qs(eu_login_route.calls[0].request.content.decode("utf-8"))
            assert eu_body["nofollow"] == ["1"]
            d_state = eu_body["redirect_uri"][0].rstrip("/").split("/")[-1]

        # Reject unexpected/cross-realm OpenID location returned by WG API
        with respx.mock(assert_all_called=True) as bad_loc_mock:
            bad_loc_mock.post("https://api.worldoftanks.com/wot/auth/login/").mock(
                return_value=httpx.Response(
                    200,
                    json={
                        "status": "ok",
                        "data": {"location": "https://ru.wargaming.net/id/openid/"},
                    },
                )
            )
            bad_start = client.post(
                "/api/v1/wg-auth/start",
                headers=headers,
                json={"realm": "na", "code_challenge": challenge, "local_redirect_port": 54321},
            )
            assert bad_start.status_code == 502
            assert bad_start.json()["detail"] == "wg_login_init_failed"

        # Callback WITHOUT wgflow cookie fails cleanly
        client.cookies.clear()
        no_cookie = client.get(
            f"/api/v1/wg-auth/callback/{d_state}",
            params={"status": "ok", "access_token": "tok", "account_id": "5555", "nickname": "DUser"},
        )
        assert no_cookie.status_code == 400 or "flow_cookie_missing_or_mismatch" in no_cookie.text

        # Non-reentrant lease check (H4): same lease_owner cannot acquire twice concurrently!
        row_prod = container.wg_auth.repo.get_by_wg_account("na", 1049454182)
        assert row_prod is not None
        la = container.wg_auth.repo.acquire_lease(row_prod.id, lease_owner="same-owner", ttl_seconds=60, allowed_origin="prod")
        lb = container.wg_auth.repo.acquire_lease(row_prod.id, lease_owner="same-owner", ttl_seconds=60, allowed_origin="prod")
        assert la is not None and lb is None
        container.wg_auth.repo.release_lease(row_prod.id, lease_owner="same-owner")
    finally:
        dbm.close()


# ---------------------------------------------------------------------------
# 6. Pre-call Leasing, 2-Strike Invalidation, Circuit Breaker & Safe Orphan GC
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_keepalive_leasing_two_strike_and_circuit_breaker(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path, wg_auth_origin="prod")
    dbm = DatabaseManager(settings.db_path).open()
    wg = WGApiClient(settings.wg_application_id, rate_per_sec=200.0)
    try:
        wg_repo = WgAuthRepository(dbm)
        svc = WgAuthService(settings, wg_repo, wg)
        assert svc.cipher is not None

        now = int(time.time())
        # Insert 3 rows nearing expiry (< 7 days)
        for idx in range(1, 4):
            rid = f"r-{idx}"
            kid, ct = svc.cipher.encrypt_str(f"tok-{idx}", aad=token_aad(rid, "na", 9000 + idx))
            wg_repo.upsert_authorization(
                row_id=rid,
                origin="prod",
                wg_application_id_hash=settings.wg_application_id_hash,
                realm="na",
                wg_account_id=9000 + idx,
                nickname=f"User{idx}",
                owner_key=f"discord_{idx}",
                token_kid=kid,
                token_ct=ct,
                token_expires_at=now + 3 * 86400,
            )

        # Pre-call lease exclusivity
        l1 = wg_repo.acquire_lease("r-1", lease_owner="inst-a", ttl_seconds=60, allowed_origin="prod")
        l2 = wg_repo.acquire_lease("r-1", lease_owner="inst-b", ttl_seconds=60, allowed_origin="prod")
        assert l1 is not None and l2 is None
        wg_repo.release_lease("r-1", lease_owner="inst-a")

        # Simulate WG returning INVALID_ACCESS_TOKEN for all 3 -> triggers circuit breaker (3 errors >= 20%)
        with respx.mock(assert_all_called=False) as mock:
            mock.post("https://api.worldoftanks.com/wot/auth/prolongate/").mock(
                return_value=httpx.Response(
                    200,
                    json={"status": "error", "error": {"code": 407, "message": "INVALID_ACCESS_TOKEN"}},
                )
            )
            stats = await svc.run_maintenance_tick()
            assert stats["circuit_broken"] == 1

        # Strike 1 leaves status as 'active' (2-strike rule!)
        row1 = wg_repo.get_by_wg_account("na", 9001)
        assert row1 is not None and row1.status == "active" and row1.first_invalid_at is not None

        # Backdate first_invalid_at by 2 hours on row 1, let row 2 & 3 succeed so circuit breaker does not trip
        with dbm.db.transaction() as tx:
            tx.execute("UPDATE wg_authorizations SET first_invalid_at = ? WHERE id = 'r-1'", [now - 7200])
        with respx.mock(assert_all_called=False) as mock:
            def _side_effect(request: httpx.Request) -> httpx.Response:
                body = request.content.decode("utf-8")
                if "tok-1" in body:
                    return httpx.Response(
                        200,
                        json={"status": "error", "error": {"code": 407, "message": "INVALID_ACCESS_TOKEN"}},
                    )
                aid_out = 9003 if "tok-3" in body else 9002
                return httpx.Response(
                    200,
                    json={
                        "status": "ok",
                        "data": {"access_token": f"NEW_ROTATED_{aid_out}", "account_id": aid_out, "expires_at": now + 14 * 86400},
                    },
                )

            mock.post("https://api.worldoftanks.com/wot/auth/prolongate/").mock(side_effect=_side_effect)
            stats2 = await svc.run_maintenance_tick()
            assert stats2["circuit_broken"] == 0
            assert stats2["invalidated"] == 1
            assert stats2["prolonged"] == 2

        row1_after = wg_repo.get_by_wg_account("na", 9001)
        assert row1_after is not None and row1_after.status == "invalid"

        # Safe orphan GC only cleans app:% orphans, NEVER Discord-owned rows
        kid_o, ct_o = svc.cipher.encrypt_str("orphan-tok", aad=token_aad("r-orphan", "na", 9999))
        wg_repo.upsert_authorization(
            row_id="r-orphan",
            origin="prod",
            wg_application_id_hash=settings.wg_application_id_hash,
            realm="na",
            wg_account_id=9999,
            nickname="OrphanApp",
            owner_key="app:nonexistent-uuid",
            token_kid=kid_o,
            token_ct=ct_o,
            token_expires_at=now + 86400,
        )
        orphans = wg_repo.list_orphaned_app_auths(origin="prod")
        assert [o.id for o in orphans] == ["r-orphan"]
        with respx.mock(assert_all_called=False) as mock:
            mock.post("https://api.worldoftanks.com/wot/auth/logout/").mock(
                return_value=httpx.Response(200, json={"status": "ok", "data": {}})
            )
            stats3 = await svc.run_maintenance_tick()
            assert stats3["orphans_cleaned"] == 1
        assert wg_repo.get_by_wg_account("na", 9999) is None
        assert wg_repo.get_by_wg_account("na", 9002) is not None  # Discord row untouched!
    finally:
        await wg.aclose()
        dbm.close()


# ---------------------------------------------------------------------------
# 7. Discord Bot: DM Allowlist, Closed-DM Ticket Discard, and Privacy Gate
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_discord_bot_wgauth_and_festive_privacy_gates(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path, registration_mode="guild_or_invite")
    dbm = DatabaseManager(settings.db_path).open()
    repo = Repository(dbm)
    wg_repo = WgAuthRepository(dbm)
    wg = WGApiClient(settings.wg_application_id, rate_per_sec=200.0)
    yuyuko = YuyukoRankClient("https://example.invalid", enabled=False)
    wg_auth = WgAuthService(settings, wg_repo, wg)
    festive = FestiveService(repo, wg, wg_auth)
    renderer = MagicMock()
    renderer.render_snowflake_card = AsyncMock(return_value=b"PNG_SNOW")
    renderer.render_santa_pool_card = AsyncMock(return_value=b"PNG_SANTA")
    i18n = I18n(Path("locales"))

    bot = WoWSDiscordBot(
        settings=settings,
        repo=repo,
        wg=wg,
        yuyuko_rank=yuyuko,
        renderer=renderer,
        i18n=i18n,
        wg_auth=wg_auth,
        festive=festive,
    )
    try:
        # DM allowlist blocks non-allowlisted commands (`bind`, `approve`) and falls back to async fetch_member (H3)
        dm_msg = MagicMock()
        dm_msg.guild = None
        dm_msg.author = SimpleNamespace(id=12345)
        fake_guild = SimpleNamespace(
            get_member=lambda _uid: None,  # Simulate empty member cache without intents.members
            fetch_member=AsyncMock(
                side_effect=lambda uid: object()
                if uid == 12345
                else (_ for _ in ()).throw(
                    discord.NotFound(SimpleNamespace(status=404, reason="Not Found"), "Unknown Member")
                )
            ),
        )
        bot.get_guild = MagicMock(return_value=fake_guild)
        assert await bot._should_accept_message_channel(dm_msg, "wgauth") is True
        assert await bot._should_accept_message_channel(dm_msg, "snow") is True
        assert await bot._should_accept_message_channel(dm_msg, "bind") is False
        assert await bot._should_accept_message_channel(dm_msg, "approve") is False

        outsider_msg = MagicMock()
        outsider_msg.guild = None
        outsider_msg.author = SimpleNamespace(id=99999)
        assert await bot._should_accept_message_channel(outsider_msg, "wgauth") is False

        # Closed DM (`discord.Forbidden`) discards ticket immediately & never charges rate limit
        closed_dm_msg = MagicMock()
        closed_dm_msg.guild = SimpleNamespace(id=999000111)
        closed_dm_msg.channel = MagicMock()
        closed_dm_msg.channel.send = AsyncMock()
        closed_dm_msg.to_reference = MagicMock(return_value=None)
        closed_dm_msg.author = MagicMock()
        closed_dm_msg.author.id = 12345
        closed_dm_msg.author.__str__ = lambda self: "Sailor#1"
        closed_dm_msg.author.send = AsyncMock(
            side_effect=discord.Forbidden(SimpleNamespace(status=403, reason="Forbidden"), "Cannot send messages")
        )

        await bot._handle_wgauth(closed_dm_msg, ["na"], "12345", "en", "wws")
        assert len(wg_auth._bot_tickets) == 0  # Ticket discarded immediately!
        assert bot._wgauth_rate.get("12345", []) == []  # Rate limit not charged!
        reply_text = closed_dm_msg.channel.send.call_args.kwargs["content"]
        assert "wg-auth/discord/" not in reply_text  # Never leaks URL in guild channel!

        # Festive card privacy gate: @mention other user MUST force allow_private=False, include_wallet=False
        repo.bind_account(discord_user_id="222", realm="na", account_id=77777, nickname="TargetPlayer")
        festive.build_snapshot = AsyncMock(
            return_value={
                "target": {"mode": "approximate", "hidden_profile": False},
                "player": {"realm": "na", "account_id": 77777, "nickname": "TargetPlayer"},
            }
        )
        wg.get_account_clan = AsyncMock(return_value=None)

        guild_msg = MagicMock()
        guild_msg.guild = SimpleNamespace(id=999000111)
        guild_msg.channel = MagicMock()
        guild_msg.channel.send = AsyncMock()
        guild_msg.to_reference = MagicMock(return_value=None)
        guild_msg.author = SimpleNamespace(id=111)

        await bot._handle_festive_card(
            guild_msg,
            rest=[],
            user_id="111",
            mentioned_user_id="222",
            lang="en",
            prefix="wws",
            is_santa=False,
        )
        call_kw = festive.build_snapshot.call_args.kwargs
        assert call_kw["allow_private"] is False
        assert call_kw["caller_owner_key"] is None
        assert call_kw["include_wallet"] is False
    finally:
        await wg.aclose()
        dbm.close()


# ---------------------------------------------------------------------------
# 8. Server-Side nofollow=1 Security Invariants, Ticket Resilience & Defaults
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_wg_login_nofollow_security_and_ticket_resilience(tmp_path: Path) -> None:
    # Maintenance auto-resolution protects shared-DB staging replicas
    base_s = _make_settings(tmp_path)
    s_prod = base_s.model_copy(update={"wg_auth_origin": "prod", "workers_enabled": True, "wg_auth_maintenance_enabled": None})
    s_api_only = base_s.model_copy(update={"wg_auth_origin": "prod", "workers_enabled": False, "wg_auth_maintenance_enabled": None})
    s_staging = base_s.model_copy(update={"wg_auth_origin": "staging", "workers_enabled": True, "wg_auth_maintenance_enabled": None})
    assert s_prod.resolved_wg_auth_maintenance_enabled is True
    assert s_api_only.resolved_wg_auth_maintenance_enabled is False
    assert s_staging.resolved_wg_auth_maintenance_enabled is False

    wg = WGApiClient("secret_app_id_xyz", rate_per_sec=200.0)
    try:
        # Valid regional + apex URLs accepted (including real captured WG nofollow=1 OpenID responses across NA/EU/ASIA)
        real_wg_urls = {
            "na": (
                "https://na.wargaming.net/id/openid/?openid.assoc_handle=%7BHMAC-SHA1%7D%7B6af74a55%7D%7BA0uzJw%3D%3D%7D"
                "&openid.mode=checkid_setup&openid.ns=http%3A%2F%2Fspecs.openid.net%2Fauth%2F2.0"
                "&openid.realm=https%3A%2F%2Fapi.worldoftanks.com%2F"
                "&openid.return_to=https%3A%2F%2Fapi.worldoftanks.com%2Fid%2Fcomplete%2F%3Fredirect_uri%3D"
                "https%253A%252F%252Fwows-dev.edwardcheng.net%252Fapi%252Fv1%252Fwg-auth%252Fcallback%252Fteststate123"
                "%26application_id%3Dsecret_app_id_xyz%26language%3Den%26expires_at%3D1796135137"
            ),
            "eu": (
                "https://eu.wargaming.net/id/openid/?openid.assoc_handle=%7BHMAC-SHA1%7D%7B6aef20de%7D%7BEq07Hw%3D%3D%7D"
                "&openid.mode=checkid_setup&openid.ns=http%3A%2F%2Fspecs.openid.net%2Fauth%2F2.0"
                "&openid.realm=https%3A%2F%2Fapi.worldoftanks.eu%2F"
                "&openid.return_to=https%3A%2F%2Fapi.worldoftanks.eu%2Fid%2Fcomplete%2F%3Fredirect_uri%3D"
                "https%253A%252F%252Fwows-dev.edwardcheng.net%252Fapi%252Fv1%252Fwg-auth%252Fcallback%252Fteststate123"
                "%26application_id%3Dsecret_app_id_xyz%26language%3Den%26expires_at%3D1796135137"
            ),
            "asia": (
                "https://asia.wargaming.net/id/openid/?openid.assoc_handle=%7BHMAC-SHA1%7D%7B6af7476d%7D%7B%2FQwjGQ%3D%3D%7D"
                "&openid.mode=checkid_setup&openid.ns=http%3A%2F%2Fspecs.openid.net%2Fauth%2F2.0"
                "&openid.realm=https%3A%2F%2Fapi.worldoftanks.asia%2F"
                "&openid.return_to=https%3A%2F%2Fapi.worldoftanks.asia%2Fid%2Fcomplete%2F%3Fredirect_uri%3D"
                "https%253A%252F%252Fwows-dev.edwardcheng.net%252Fapi%252Fv1%252Fwg-auth%252Fcallback%252Fteststate123"
                "%26application_id%3Dsecret_app_id_xyz%26language%3Dth%26expires_at%3D1796135137"
            ),
        }
        with respx.mock(assert_all_called=True) as mock:
            mock.post("https://api.worldoftanks.com/wot/auth/login/").mock(
                return_value=httpx.Response(200, json={"status": "ok", "data": {"location": real_wg_urls["na"]}})
            )
            mock.post("https://api.worldoftanks.eu/wot/auth/login/").mock(
                return_value=httpx.Response(200, json={"status": "ok", "data": {"location": real_wg_urls["eu"]}})
            )
            mock.post("https://api.worldoftanks.asia/wot/auth/login/").mock(
                return_value=httpx.Response(200, json={"status": "ok", "data": {"location": real_wg_urls["asia"]}})
            )
            for rlm in ("na", "eu", "asia"):
                got = await wg.auth_login_url(rlm, "https://wows-dev.edwardcheng.net/api/v1/wg-auth/callback/teststate123", 1796135137)
                assert got == real_wg_urls[rlm]

        # Malicious / malformed locations all rejected as WGApiError (never ValueError/AttributeError)
        bad_payloads = [
            ["not-a-dict"],
            {"status": "error", "error": "string_error"},
            {"status": "ok", "data": {"location": ""}},
            {"status": "ok", "data": {"location": "http://na.wargaming.net/id/openid/"}},
            {"status": "ok", "data": {"location": "https://eu.wargaming.net/id/openid/"}},
            {"status": "ok", "data": {"location": "https://na.wargaming.net:8443/id/openid/"}},
            {"status": "ok", "data": {"location": "https://na.wargaming.net:abc/id/openid/"}},
            {"status": "ok", "data": {"location": "https://@na.wargaming.net/id/openid/"}},
            {"status": "ok", "data": {"location": "https://na.wargaming.net/id/logout/"}},
            {"status": "ok", "data": {"location": "https://na.wargaming.net/id/../shop/"}},
            {"status": "ok", "data": {"location": "https://na.wargaming.net/id/%2e%2e/shop/"}},
            {"status": "ok", "data": {"location": "https://na.wargaming.net/id/..\\shop/"}},
            {"status": "ok", "data": {"location": "https://na.wargaming.net/id/openid/?a=1\r\nSet-Cookie:x=1"}},
            {"status": "ok", "data": {"location": "https://na.wargaming.net/id/openid/#frag"}},
        ]
        for body in bad_payloads:
            with respx.mock(assert_all_called=True) as mock:
                mock.post("https://api.worldoftanks.com/wot/auth/login/").mock(
                    return_value=httpx.Response(200, json=body)
                )
                with pytest.raises(WGApiError) as exc_info:
                    await wg.auth_login_url("na", "https://stats.example.com/api/v1/wg-auth/callback/s", 9999999999)
                assert "secret_app_id_xyz" not in str(exc_info.value)
    finally:
        await wg.aclose()

    # Non-HTTPS redirect base (including 127.0.0.1 spoof domain) rejected with 503 on both desktop & Discord
    bad_base_settings = _make_settings(tmp_path).model_copy(
        update={"api_public_url": "http://127.0.0.1.attacker.example"}
    )
    dbm = DatabaseManager(bad_base_settings.db_path).open()
    wg2 = WGApiClient(bad_base_settings.wg_application_id, rate_per_sec=200.0)
    try:
        svc_bad = WgAuthService(bad_base_settings, WgAuthRepository(dbm), wg2)
        with pytest.raises(WgAuthError) as e_d:
            await svc_bad.start_desktop_flow(
                app_account_id="a1",
                owner_key="app:a1",
                realm="na",
                code_challenge="x" * 43,
                local_redirect_port=54321,
            )
        assert e_d.value.status_code == 503
        with pytest.raises(WgAuthError) as e_bot:
            svc_bad.create_discord_ticket(discord_user_id="123", discord_username="U", realm="na")
        assert e_bot.value.status_code == 503
    finally:
        await wg2.aclose()
        dbm.close()

    # Discord /go transient failure preserves ticket (with retry link), leaves 0 pending state,
    # succeeds on retry, and evicts after 3 consecutive failures
    retry_dir = tmp_path / "retry"
    retry_dir.mkdir()
    client, container, dbm2 = _build_wg_app(retry_dir)
    try:
        t1, _, _ = container.wg_auth.create_discord_ticket(
            discord_user_id="777111", discord_username="RetryUser", realm="na"
        )
        with respx.mock(assert_all_called=True) as mock:
            mock.post("https://api.worldoftanks.com/wot/auth/login/").mock(
                return_value=httpx.Response(
                    200,
                    json={"status": "error", "error": {"code": 407, "message": "INVALID_IP_ADDRESS"}},
                )
            )
            fail_resp = client.post(f"/api/v1/wg-auth/discord/{t1}/go", follow_redirects=False)
            assert fail_resp.status_code == 502
            assert f"/api/v1/wg-auth/discord/{t1}" in fail_resp.text
            assert len(container.wg_auth._pending_by_state) == 0
            assert t1 in container.wg_auth._bot_tickets

        with respx.mock(assert_all_called=True) as mock:
            mock.post("https://api.worldoftanks.com/wot/auth/login/").mock(
                return_value=httpx.Response(
                    200, json={"status": "ok", "data": {"location": "https://na.wargaming.net/id/openid/?ok=1"}}
                )
            )
            ok_resp = client.post(f"/api/v1/wg-auth/discord/{t1}/go", follow_redirects=False)
            assert ok_resp.status_code == 303
            assert t1 not in container.wg_auth._bot_tickets

        # 3 consecutive failures evict ticket so a single ticket cannot amplify WG API calls forever
        t2, _, _ = container.wg_auth.create_discord_ticket(
            discord_user_id="777222", discord_username="EvictUser", realm="na"
        )
        for _ in range(3):
            with respx.mock(assert_all_called=True) as mock:
                mock.post("https://api.worldoftanks.com/wot/auth/login/").mock(
                    return_value=httpx.Response(500, json={"status": "error"})
                )
                r = client.post(f"/api/v1/wg-auth/discord/{t2}/go", follow_redirects=False)
                assert r.status_code == 502
        assert t2 not in container.wg_auth._bot_tickets
        assert client.post(f"/api/v1/wg-auth/discord/{t2}/go", follow_redirects=False).status_code == 400
    finally:
        dbm2.close()


# ---------------------------------------------------------------------------
# 10. Shared-DB Prod + Staging Simultaneous Authorization (Separate Keyrings)
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_prod_and_staging_coexist_with_separate_keyrings_on_shared_db(tmp_path: Path) -> None:
    """Prod (prod-k1) and Staging (stg-k1) sharing one SQLite DB must stay active simultaneously."""
    prod_key = f"prod-k1:{TEST_KEY_1}"
    stg_key = f"stg-k1:{TEST_KEY_2}"
    db_path = tmp_path / "wg_test.db"
    dbm = DatabaseManager(db_path).open()

    prod_settings = _make_settings(tmp_path, wg_auth_origin="prod", wg_token_keys=prod_key)
    stg_settings = _make_settings(tmp_path, wg_auth_origin="staging", wg_token_keys=stg_key)
    prod_wg = WGApiClient(prod_settings.wg_application_id, rate_per_sec=200.0)
    stg_wg = WGApiClient(stg_settings.wg_application_id, rate_per_sec=200.0)

    try:
        prod_svc = WgAuthService(prod_settings, WgAuthRepository(dbm, origin="prod"), prod_wg)
        stg_svc = WgAuthService(stg_settings, WgAuthRepository(dbm, origin="staging"), stg_wg)

        owner_key = "app:shared-user"
        aid = 1049454182
        now = int(time.time())

        async def _complete_desktop_auth(svc: WgAuthService, token_val: str, gold: int) -> dict:
            verifier = f"verifier_{token_val}_" + "a" * 32
            challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).decode("ascii").rstrip("=")
            with respx.mock(assert_all_called=True) as mock:
                mock.post("https://api.worldoftanks.com/wot/auth/login/").mock(
                    return_value=httpx.Response(
                        200, json={"status": "ok", "data": {"location": "https://na.wargaming.net/id/openid/?ok=1"}}
                    )
                )
                start = await svc.start_desktop_flow(
                    app_account_id="shared-user",
                    owner_key=owner_key,
                    realm="na",
                    code_challenge=challenge,
                    local_redirect_port=51234,
                )
            with respx.mock(assert_all_called=True) as mock:
                mock.post("https://api.worldofwarships.com/wows/account/info/").mock(
                    return_value=httpx.Response(
                        200,
                        json={
                            "status": "ok",
                            "data": {
                                str(aid): {
                                    "nickname": "Player_1159465670",
                                    "private": {"port": [4179605456], "gold": gold, "credits": 1000, "free_xp": 500},
                                }
                            },
                        },
                    )
                )
                mock.post("https://api.worldoftanks.com/wot/auth/prolongate/").mock(
                    return_value=httpx.Response(
                        200,
                        json={
                            "status": "ok",
                            "data": {"access_token": f"ROTATED_{token_val}", "account_id": aid, "expires_at": now + 14 * 86400},
                        },
                    )
                )
                cb = await svc.handle_wg_callback(
                    state=start["state"],
                    raw_params={
                        "status": "ok",
                        "access_token": f"URL_{token_val}",
                        "account_id": str(aid),
                        "nickname": "Player_1159465670",
                    },
                )
            ex_code = parse_qs(urlparse(cb["url"]).query)["exchange_code"][0]
            return await svc.exchange_desktop_code(
                caller_app_account_id="shared-user",
                caller_owner_key=owner_key,
                exchange_code=ex_code,
                state=start["state"],
                code_verifier=verifier,
            )

        # 1. Authorize on PROD -> prod works, staging sees [] (NOT undecryptable!)
        prod_auth = await _complete_desktop_auth(prod_svc, "PROD_1", gold=1111)
        assert prod_auth["status"] == "active"
        assert prod_auth["origin"] == "prod"
        assert stg_svc.list_authorizations(owner_key=owner_key) == []

        # 2. Authorize on STAGING -> staging works AND prod STILL works!
        stg_auth = await _complete_desktop_auth(stg_svc, "STG_1", gold=2222)
        assert stg_auth["status"] == "active"
        assert stg_auth["origin"] == "staging"

        prod_list = prod_svc.list_authorizations(owner_key=owner_key)
        stg_list = stg_svc.list_authorizations(owner_key=owner_key)
        assert len(prod_list) == 1 and prod_list[0]["status"] == "active" and prod_list[0]["origin"] == "prod"
        assert len(stg_list) == 1 and stg_list[0]["status"] == "active" and stg_list[0]["origin"] == "staging"

        prod_port, prod_meta = await prod_svc.get_private_port_payload(
            owner_key=owner_key, fallback_owner_key=None, realm="na", wg_account_id=aid
        )
        stg_port, stg_meta = await stg_svc.get_private_port_payload(
            owner_key=owner_key, fallback_owner_key=None, realm="na", wg_account_id=aid
        )
        assert prod_port is not None and prod_port["gold"] == 1111 and prod_meta["mode"] == "authorized"
        assert stg_port is not None and stg_port["gold"] == 2222 and stg_meta["mode"] == "authorized"

        # Admin summary aggregates both origins accurately
        summary = prod_svc.repo.admin_summary()
        origins_seen = {item["origin"] for item in summary["by_status"]}
        assert origins_seen == {"prod", "staging"}

        # 3. Revoking on STAGING leaves PROD active & decryptable!
        with respx.mock(assert_all_called=False) as mock:
            mock.post("https://api.worldoftanks.com/wot/auth/logout/").mock(
                return_value=httpx.Response(200, json={"status": "ok"})
            )
            await stg_svc.revoke_authorization(
                owner_key=owner_key, fallback_owner_key=None, realm="na", wg_account_id=aid, audit_actor_id="u1"
            )
        assert stg_svc.list_authorizations(owner_key=owner_key) == []
        prod_port_after, _ = await prod_svc.get_private_port_payload(
            owner_key=owner_key, fallback_owner_key=None, realm="na", wg_account_id=aid
        )
        assert prod_port_after is not None and prod_port_after["gold"] == 1111
    finally:
        await prod_wg.aclose()
        await stg_wg.aclose()
        dbm.close()


@pytest.mark.asyncio
async def test_v10_migration_backfills_legacy_staging_row_and_prod_reauth_recovers(tmp_path: Path) -> None:
    """Upgrading a v9 DB where staging overwrote wg_authorizations preserves staging AND lets prod recover cleanly."""
    from wows_bot.db.schema import (
        MIGRATION_V1_SQL,
        MIGRATION_V2_SQL,
        MIGRATION_V3_SQL,
        MIGRATION_V4_SQL,
        MIGRATION_V5_SQL,
        MIGRATION_V6_SQL,
        MIGRATION_V7_SQL,
        MIGRATION_V8_SQL,
        MIGRATION_V9_SQL,
    )

    prod_key = f"prod-k1:{TEST_KEY_1}"
    stg_key = f"stg-k1:{TEST_KEY_2}"
    stg_cipher = TokenCipher.from_env_string(stg_key)
    prod_cipher = TokenCipher.from_env_string(prod_key)

    db_path = tmp_path / "wg_test.db"
    conn = sqlite3.connect(str(db_path))
    for stmt in (
        *MIGRATION_V1_SQL,
        *MIGRATION_V2_SQL,
        *MIGRATION_V3_SQL,
        *MIGRATION_V4_SQL,
        *MIGRATION_V5_SQL,
        *MIGRATION_V6_SQL,
        *MIGRATION_V7_SQL,
        *MIGRATION_V8_SQL,
        *MIGRATION_V9_SQL,
    ):
        conn.execute(stmt)

    now = int(time.time())
    aid = 1049454182
    legacy_stg_id = "legacy-stg-row"
    t_kid, t_ct = stg_cipher.encrypt_str("STG_TOK", aad=token_aad(legacy_stg_id, "na", aid))
    s_kid, s_ct = stg_cipher.encrypt_json(
        {"port": [1001], "gold": 777, "credits": 10, "free_xp": 5, "nickname": "LegacyCap"},
        aad=snapshot_aad(legacy_stg_id, "na", aid),
    )
    conn.execute(
        """
        INSERT INTO wg_authorizations (
            id, origin, wg_application_id_hash, realm, wg_account_id, nickname,
            owner_key, token_kid, token_ct, token_expires_at, token_gen, status,
            last_used_at, last_prolonged_at, prolong_fail_count, first_invalid_at,
            last_transferred_at, lease_owner, lease_until, created_at, updated_at
        ) VALUES (?, 'staging', 'h', 'na', ?, 'LegacyCap', 'app:u1', ?, ?, ?, 1, 'active', ?, ?, 0, NULL, 0, '', 0, ?, ?)
        """,
        (legacy_stg_id, aid, t_kid, t_ct, now + 86400 * 10, now, now, now, now),
    )
    conn.execute(
        """
        INSERT INTO wg_private_snapshots (
            realm, wg_account_id, authorization_id, payload_kid, payload_ct, ship_count, fetched_at
        ) VALUES ('na', ?, ?, ?, ?, 1, ?)
        """,
        (aid, legacy_stg_id, s_kid, s_ct, now),
    )
    conn.execute("PRAGMA user_version = 9")
    conn.commit()
    conn.close()

    # Open with v10 migration
    dbm = DatabaseManager(db_path).open()
    prod_settings = _make_settings(tmp_path, wg_auth_origin="prod", wg_token_keys=prod_key)
    stg_settings = _make_settings(tmp_path, wg_auth_origin="staging", wg_token_keys=stg_key)
    prod_wg = WGApiClient(prod_settings.wg_application_id, rate_per_sec=200.0)
    stg_wg = WGApiClient(stg_settings.wg_application_id, rate_per_sec=200.0)
    try:
        prod_svc = WgAuthService(prod_settings, WgAuthRepository(dbm, origin="prod"), prod_wg)
        stg_svc = WgAuthService(stg_settings, WgAuthRepository(dbm, origin="staging"), stg_wg)

        # Staging works immediately from backfilled row + snapshot
        stg_port, stg_meta = await stg_svc.get_private_port_payload(
            owner_key="app:u1", fallback_owner_key=None, realm="na", wg_account_id=aid
        )
        assert stg_port is not None and stg_port["gold"] == 777 and stg_meta["mode"] == "authorized"

        # Legacy non-prod row was moved OUT of wg_authorizations so even pre-v10 v0.0.7 prod sees []
        assert dbm.db.query("SELECT * FROM wg_authorizations WHERE owner_key = 'app:u1'") == []
        assert dbm.db.query("SELECT * FROM wg_private_snapshots WHERE realm = 'na' AND wg_account_id = ?", [aid]) == []
        assert prod_svc.list_authorizations(owner_key="app:u1") == []

        # Full desktop auth flow on prod succeeds cleanly alongside backfilled staging row
        verifier = "verifier_prod_recover_" + "a" * 32
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).decode("ascii").rstrip("=")
        with respx.mock(assert_all_called=True) as mock:
            mock.post("https://api.worldoftanks.com/wot/auth/login/").mock(
                return_value=httpx.Response(
                    200, json={"status": "ok", "data": {"location": "https://na.wargaming.net/id/openid/?ok=1"}}
                )
            )
            start = await prod_svc.start_desktop_flow(
                app_account_id="u1",
                owner_key="app:u1",
                realm="na",
                code_challenge=challenge,
                local_redirect_port=51234,
            )
        with respx.mock(assert_all_called=True) as mock:
            mock.post("https://api.worldofwarships.com/wows/account/info/").mock(
                return_value=httpx.Response(
                    200,
                    json={
                        "status": "ok",
                        "data": {
                            str(aid): {
                                "nickname": "LegacyCap",
                                "private": {"port": [2002], "gold": 999, "credits": 100, "free_xp": 50},
                            }
                        },
                    },
                )
            )
            mock.post("https://api.worldoftanks.com/wot/auth/prolongate/").mock(
                return_value=httpx.Response(
                    200,
                    json={
                        "status": "ok",
                        "data": {"access_token": "PROD_ROTATED_TOK", "account_id": aid, "expires_at": now + 14 * 86400},
                    },
                )
            )
            cb = await prod_svc.handle_wg_callback(
                state=start["state"],
                raw_params={"status": "ok", "access_token": "PROD_URL_TOK", "account_id": str(aid), "nickname": "LegacyCap"},
            )
        ex_code = parse_qs(urlparse(cb["url"]).query)["exchange_code"][0]
        prod_ex = await prod_svc.exchange_desktop_code(
            caller_app_account_id="u1",
            caller_owner_key="app:u1",
            exchange_code=ex_code,
            state=start["state"],
            code_verifier=verifier,
        )
        assert prod_ex["status"] == "active"
        prod_port, _ = await prod_svc.get_private_port_payload(
            owner_key="app:u1", fallback_owner_key=None, realm="na", wg_account_id=aid
        )
        assert prod_port is not None and prod_port["gold"] == 999

        # And staging STILL works!
        stg_port_after, _ = await stg_svc.get_private_port_payload(
            owner_key="app:u1", fallback_owner_key=None, realm="na", wg_account_id=aid
        )
        assert stg_port_after is not None and stg_port_after["gold"] == 777

        # Defense-in-depth: if a pre-v10 staging process writes a row into wg_authorizations AFTER migration,
        # prod replacing it preserves/backfills that staging row into wg_origin_* first.
        aid2 = 2049454182
        late_stg_id = "late-legacy-stg-row"
        lt_kid, lt_ct = stg_cipher.encrypt_str("LATE_STG_TOK", aad=token_aad(late_stg_id, "na", aid2))
        ls_kid, ls_ct = stg_cipher.encrypt_json(
            {"port": [3003], "gold": 555, "credits": 1, "free_xp": 2, "nickname": "LateCap"},
            aad=snapshot_aad(late_stg_id, "na", aid2),
        )
        with dbm.db.transaction() as tx:
            tx.execute(
                """
                INSERT INTO wg_authorizations (
                    id, origin, wg_application_id_hash, realm, wg_account_id, nickname,
                    owner_key, token_kid, token_ct, token_expires_at, token_gen, status,
                    last_used_at, last_prolonged_at, prolong_fail_count, first_invalid_at,
                    last_transferred_at, lease_owner, lease_until, created_at, updated_at
                ) VALUES (?, 'staging', 'h', 'na', ?, 'LateCap', 'app:u1', ?, ?, ?, 1, 'active', ?, ?, 0, NULL, 0, '', 0, ?, ?)
                """,
                [late_stg_id, aid2, lt_kid, lt_ct, now + 86400 * 10, now, now, now, now],
            )
            tx.execute(
                """
                INSERT INTO wg_private_snapshots (
                    realm, wg_account_id, authorization_id, payload_kid, payload_ct, ship_count, fetched_at
                ) VALUES ('na', ?, ?, ?, ?, 1, ?)
                """,
                [aid2, late_stg_id, ls_kid, ls_ct, now],
            )
        new_prod_id = prod_svc.repo.new_row_id()
        pt_kid, pt_ct = prod_cipher.encrypt_str("PROD_NEW_TOK", aad=token_aad(new_prod_id, "na", aid2))
        saved_prod = prod_svc.repo.upsert_authorization(
            row_id=new_prod_id,
            origin="prod",
            wg_application_id_hash=prod_settings.wg_application_id_hash,
            realm="na",
            wg_account_id=aid2,
            nickname="LateCap",
            owner_key="app:u1",
            token_kid=pt_kid,
            token_ct=pt_ct,
            token_expires_at=now + 86400 * 14,
        )
        assert saved_prod.id == new_prod_id
        assert prod_cipher.decrypt_str(
            saved_prod.token_kid, saved_prod.token_ct, aad=token_aad(saved_prod.id, "na", aid2)
        ) == "PROD_NEW_TOK"
        # Late staging row was preserved into wg_origin_* and decrypts cleanly on staging!
        late_stg_port, _ = await stg_svc.get_private_port_payload(
            owner_key="app:u1", fallback_owner_key=None, realm="na", wg_account_id=aid2
        )
        assert late_stg_port is not None and late_stg_port["gold"] == 555
    finally:
        await prod_wg.aclose()
        await stg_wg.aclose()
        dbm.close()


def test_link_discord_and_delete_account_sync_origin_scoped_auths(tmp_path: Path) -> None:
    """Linking Discord rekeys both prod and staging rows; admin delete cleans synthetic rows from both."""
    dbm = DatabaseManager(tmp_path / "sync_origins.db").open()
    try:
        accounts = AccountsRepository(dbm)
        prod_repo = WgAuthRepository(dbm, origin="prod")
        stg_repo = WgAuthRepository(dbm, origin="staging")
        now = int(time.time())

        acc = accounts.create_email_account(
            email="dual@example.com", password_hash="h", display_name="Dual", email_verified=True, is_approved=True
        )
        synth = f"app:{acc.id}"
        for repo, org in ((prod_repo, "prod"), (stg_repo, "staging")):
            rid = repo.new_row_id()
            repo.upsert_authorization(
                row_id=rid, origin=org, wg_application_id_hash="h", realm="na", wg_account_id=5050,
                nickname="DualCap", owner_key=synth, token_kid=f"{org}-k1", token_ct="ct",
                token_expires_at=now + 86400,
            )
            repo.upsert_snapshot(
                realm="na", wg_account_id=5050, authorization_id=rid,
                payload_kid=f"{org}-k1", payload_ct="sct", ship_count=1,
            )

        accounts.link_discord_account(
            app_account_id=acc.id, discord_user_id="disc-999", discord_username="Dual#1", avatar_url=""
        )
        assert prod_repo.get_for_owner("disc-999", "na", 5050) is not None
        assert stg_repo.get_for_owner("disc-999", "na", 5050) is not None
        assert prod_repo.get_for_owner(synth, "na", 5050) is None
        assert stg_repo.get_for_owner(synth, "na", 5050) is None

        # Separate unlinked account deleted by admin cleans both prod & staging synthetic rows + snapshots
        acc2 = accounts.create_email_account(
            email="del@example.com", password_hash="h", display_name="Del", email_verified=True, is_approved=True
        )
        synth2 = f"app:{acc2.id}"
        for repo, org in ((prod_repo, "prod"), (stg_repo, "staging")):
            rid = repo.new_row_id()
            repo.upsert_authorization(
                row_id=rid, origin=org, wg_application_id_hash="h", realm="eu", wg_account_id=6060,
                nickname="DelCap", owner_key=synth2, token_kid=f"{org}-k1", token_ct="ct",
                token_expires_at=now + 86400,
            )
            repo.upsert_snapshot(
                realm="eu", wg_account_id=6060, authorization_id=rid,
                payload_kid=f"{org}-k1", payload_ct="sct", ship_count=1,
            )

        accounts.delete_account_admin(acc2.id, admin_actor="admin")
        assert prod_repo.get_by_wg_account("eu", 6060) is None
        assert stg_repo.get_by_wg_account("eu", 6060) is None
        assert prod_repo.get_snapshot("eu", 6060) is None
        assert stg_repo.get_snapshot("eu", 6060) is None
        # Discord-linked rows for acc1 are strictly preserved in both tables!
        assert prod_repo.get_by_wg_account("na", 5050) is not None
        assert stg_repo.get_by_wg_account("na", 5050) is not None
    finally:
        dbm.close()


def test_v10_triggers_sync_legacy_v007_mutations_and_binding_protection(tmp_path: Path) -> None:
    """SQLite triggers keep wg_origin_* synced even on v0.0.7 raw mutations; staging can't hijack prod bindings."""
    dbm = DatabaseManager(tmp_path / "triggers_and_bindings.db").open()
    try:
        accounts = AccountsRepository(dbm)
        repo = Repository(dbm)
        prod_repo = WgAuthRepository(dbm, origin="prod")
        stg_repo = WgAuthRepository(dbm, origin="staging")
        now = int(time.time())

        # 1. Simulate a v0.0.7 prod process linking Discord via raw UPDATE app_accounts (no v10 app code)
        acc = accounts.create_email_account(
            email="legacy_link@example.com", password_hash="h", display_name="LegacyLink", email_verified=True, is_approved=True
        )
        synth = f"app:{acc.id}"
        stg_rid = stg_repo.new_row_id()
        stg_repo.upsert_authorization(
            row_id=stg_rid, origin="staging", wg_application_id_hash="h", realm="na", wg_account_id=7070,
            nickname="TrigCap", owner_key=synth, token_kid="stg-k1", token_ct="ct", token_expires_at=now + 86400,
        )
        with dbm.db.transaction() as tx:
            tx.execute(
                "UPDATE app_accounts SET discord_user_id = 'disc-v007', updated_at = ? WHERE id = ?",
                [now, acc.id],
            )
        assert stg_repo.get_for_owner("disc-v007", "na", 7070) is not None
        assert stg_repo.get_for_owner(synth, "na", 7070) is None
        # Subsequent unlink leaves the credential with Discord, not app:<id>
        with dbm.db.transaction() as tx:
            tx.execute("UPDATE app_accounts SET discord_user_id = NULL, updated_at = ? WHERE id = ?", [now, acc.id])
        assert stg_repo.get_for_owner(synth, "na", 7070) is None
        assert stg_repo.get_for_owner("disc-v007", "na", 7070) is not None

        # 2. Simulate a v0.0.7 prod process deleting an app_account via raw DELETE FROM app_accounts
        acc_del = accounts.create_email_account(
            email="legacy_del@example.com", password_hash="h", display_name="LegacyDel", email_verified=True, is_approved=True
        )
        synth_del = f"app:{acc_del.id}"
        stg_rid2 = stg_repo.new_row_id()
        stg_repo.upsert_authorization(
            row_id=stg_rid2, origin="staging", wg_application_id_hash="h", realm="eu", wg_account_id=8080,
            nickname="DelTrigCap", owner_key=synth_del, token_kid="stg-k1", token_ct="ct", token_expires_at=now + 86400,
        )
        stg_repo.upsert_snapshot(
            realm="eu", wg_account_id=8080, authorization_id=stg_rid2, payload_kid="stg-k1", payload_ct="sct", ship_count=2
        )
        with dbm.db.transaction() as tx:
            tx.execute("DELETE FROM app_accounts WHERE id = ?", [acc_del.id])
        assert stg_repo.get_by_wg_account("eu", 8080) is None
        assert stg_repo.get_snapshot("eu", 8080) is None

        # 3. Cross-origin binding protection: staging cannot steal user_bindings from an active prod owner
        prod_rid = prod_repo.new_row_id()
        prod_repo.upsert_authorization(
            row_id=prod_rid, origin="prod", wg_application_id_hash="h", realm="na", wg_account_id=9090,
            nickname="ProdOwner", owner_key="disc-prod-owner", token_kid="prod-k1", token_ct="ct",
            token_expires_at=now + 86400,
        )
        assert prod_repo.claim_verified_binding(
            owner_key="disc-prod-owner", realm="na", wg_account_id=9090, nickname="ProdOwner", make_default=True
        ) is True
        # Different user on staging tries to claim binding for the same WG account -> blocked!
        assert stg_repo.claim_verified_binding(
            owner_key="disc-stg-other", realm="na", wg_account_id=9090, nickname="ProdOwner", make_default=True
        ) is False
        owner_bindings = repo.list_bindings("disc-prod-owner")
        assert [(b.realm, b.account_id) for b in owner_bindings] == [("na", 9090)]
        assert repo.list_bindings("disc-stg-other") == []

        # Squatter with two bindings loses default binding -> remaining binding is promoted to is_default=1
        repo.bind_account(discord_user_id="disc-squatter", realm="na", account_id=22222, nickname="OwnShip")
        repo.bind_account(discord_user_id="disc-squatter", realm="na", account_id=11111, nickname="Squatted")
        assert repo.get_default_binding("disc-squatter") is not None
        assert repo.get_default_binding("disc-squatter").account_id == 11111  # type: ignore[union-attr]
        assert prod_repo.claim_verified_binding(
            owner_key="disc-real-owner", realm="na", wg_account_id=11111, nickname="Squatted", make_default=True
        ) is True
        squatter_left = repo.list_bindings("disc-squatter")
        assert len(squatter_left) == 1 and squatter_left[0].account_id == 22222 and squatter_left[0].is_default is True
    finally:
        dbm.close()


@pytest.mark.asyncio
async def test_private_port_transfer_race_concurrent_commit_and_maintenance_default(tmp_path: Path) -> None:
    """Ownership transfer never leaks private data; concurrent first commit raises 409; maintenance default resolves properly."""
    prod_key = f"prod-k1:{TEST_KEY_1}"
    stg_key = f"stg-k1:{TEST_KEY_2}"
    db_path = tmp_path / "race_and_maint.db"
    dbm = DatabaseManager(db_path).open()

    # Leave wg_auth_maintenance_enabled=None (real Docker Compose default!)
    prod_settings = _make_settings(tmp_path, wg_auth_origin="prod", wg_token_keys=prod_key).model_copy(
        update={"wg_auth_maintenance_enabled": None}
    )
    stg_settings = _make_settings(tmp_path, wg_auth_origin="staging", wg_token_keys=stg_key).model_copy(
        update={"wg_auth_maintenance_enabled": None}
    )
    prod_wg = WGApiClient(prod_settings.wg_application_id, rate_per_sec=200.0)
    stg_wg = WGApiClient(stg_settings.wg_application_id, rate_per_sec=200.0)

    try:
        prod_svc = WgAuthService(prod_settings, WgAuthRepository(dbm, origin="prod"), prod_wg)
        stg_svc = WgAuthService(stg_settings, WgAuthRepository(dbm, origin="staging"), stg_wg)
        assert prod_svc.cipher is not None

        now = int(time.time())
        aid = 445566
        rid = prod_svc.repo.new_row_id()
        kid, ct = prod_svc.cipher.encrypt_str("OWNER_A_TOK", aad=token_aad(rid, "na", aid))
        row_a = prod_svc.repo.upsert_authorization(
            row_id=rid,
            origin="prod",
            wg_application_id_hash=prod_settings.wg_application_id_hash,
            realm="na",
            wg_account_id=aid,
            nickname="RaceCap",
            owner_key="owner-A",
            token_kid=kid,
            token_ct=ct,
            token_expires_at=now + 3 * 86400,  # < 7 days so due for prolong
        )
        # 1. Resolved maintenance flag works when wg_auth_maintenance_enabled=None
        assert prod_svc.serialize_authorization(row_a)["keep_alive"] is True
        stg_row = stg_svc.repo.upsert_authorization(
            row_id=stg_svc.repo.new_row_id(),
            origin="staging",
            wg_application_id_hash=stg_settings.wg_application_id_hash,
            realm="na",
            wg_account_id=aid,
            nickname="RaceCap",
            owner_key="owner-A",
            token_kid="stg-k1",
            token_ct="ct",
            token_expires_at=now + 3 * 86400,
        )
        assert stg_svc.serialize_authorization(stg_row)["keep_alive"] is False
        # Prod maintenance tick actually runs and prolongs when wg_auth_maintenance_enabled is None!
        with respx.mock(assert_all_called=True) as mock:
            mock.post("https://api.worldoftanks.com/wot/auth/prolongate/").mock(
                return_value=httpx.Response(
                    200,
                    json={
                        "status": "ok",
                        "data": {"access_token": "OWNER_A_PROLONGED", "account_id": aid, "expires_at": now + 14 * 86400},
                    },
                )
            )
            tick_stats = await prod_svc.run_maintenance_tick()
            assert tick_stats["prolonged"] == 1
        # Staging tick is a no-op when wg_auth_maintenance_enabled is None
        stg_tick = await stg_svc.run_maintenance_tick()
        assert stg_tick["prolonged"] == 0

        # 2. Concurrent first-time commit with different row_id raises ValueError (409 wg_auth_retry_required)
        other_rid = prod_svc.repo.new_row_id()
        with pytest.raises(ValueError, match="row_id_changed_during_commit"):
            prod_svc.repo.upsert_authorization(
                row_id=other_rid,
                origin="prod",
                wg_application_id_hash=prod_settings.wg_application_id_hash,
                realm="na",
                wg_account_id=aid,
                nickname="RaceCap",
                owner_key="owner-A",
                token_kid=kid,
                token_ct=ct,
                token_expires_at=now + 14 * 86400,
                expected_existing_row_id=None,
            )

        # 3. Ownership transfer race: owner-A had a stale snapshot; while owner-A's foreground refresh
        # runs (407 INVALID_ACCESS_TOKEN on old token), row transfers to owner-B reusing `rid`.
        # Owner-A MUST NOT receive owner-B's fresh data OR stale snapshot fallback!
        row_a_cur = prod_svc.repo.get_by_id(rid)
        assert row_a_cur is not None
        s_kid, s_ct = prod_svc.cipher.encrypt_json(
            {"port": [111], "gold": 100, "credits": 0, "free_xp": 0, "nickname": "RaceCap"},
            aad=snapshot_aad(rid, "na", aid),
        )
        old_snap = prod_svc.repo.upsert_snapshot(
            realm="na", wg_account_id=aid, authorization_id=rid, payload_kid=s_kid, payload_ct=s_ct, ship_count=1
        )
        assert old_snap is not None
        with dbm.db.transaction() as tx:
            tx.execute(
                "UPDATE wg_private_snapshots SET fetched_at = ? WHERE realm = 'na' AND wg_account_id = ?",
                [now - 600, aid],
            )
        old_snap = prod_svc.repo.get_snapshot("na", aid)
        assert old_snap is not None

        def _wg_407_during_transfer(_request: httpx.Request) -> httpx.Response:
            # Transfer row to owner-B in-flight (reusing rid, bumping token_gen)
            b_kid, b_ct = prod_svc.cipher.encrypt_str("OWNER_B_SECRET_TOK", aad=token_aad(rid, "na", aid))
            prod_svc.repo.upsert_authorization(
                row_id=rid,
                origin="prod",
                wg_application_id_hash=prod_settings.wg_application_id_hash,
                realm="na",
                wg_account_id=aid,
                nickname="RaceCap",
                owner_key="owner-B",
                token_kid=b_kid,
                token_ct=b_ct,
                token_expires_at=now + 14 * 86400,
                is_transfer=True,
                expected_existing_row_id=rid,
            )
            return httpx.Response(
                200,
                json={"status": "error", "error": {"code": 407, "message": "INVALID_ACCESS_TOKEN"}},
            )

        with respx.mock(assert_all_called=True) as mock:
            mock.post("https://api.worldofwarships.com/wows/account/info/").mock(side_effect=_wg_407_during_transfer)
            payload_a, meta_a = await prod_svc._fetch_and_save_private_port(
                row=row_a_cur,
                realm="na",
                wg_account_id=aid,
                force_refresh=True,
                decrypted_snap={"port": [111], "gold": 100},
                snap=old_snap,
                priority=0,
                allowed_owner_keys={"owner-A"},
            )
        assert payload_a is None
        assert meta_a["mode"] == "approximate"
        assert meta_a["auth_status"] == "revoked"
    finally:
        await prod_wg.aclose()
        await stg_wg.aclose()
        dbm.close()
