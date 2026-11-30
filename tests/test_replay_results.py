"""Replay battle-results ingestion: field-name resolution, sanity checks, cross-squad sharing."""

from __future__ import annotations

import asyncio
import copy
import json
import sqlite3
import time
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx
from fastapi.testclient import TestClient

from wows_bot.api.app import ApiContainer, create_api_app
from wows_bot.clients.wg_api import WGApiClient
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
    DatabaseManager,
)
from wows_bot.services.auth import AuthService
from wows_bot.services.events import EventBus
from wows_bot.services.mailer import MailerService
from wows_bot.services.queries import QueryService
from wows_bot.services.radar import RadarService, match_roster_key
from wows_bot.services.replay_results import (
    BUNDLED_DIR,
    ReplayConstantsStore,
    ReplayResultsError,
    normalize_results,
    parse_build,
)

FIXTURE = Path(__file__).parent / "fixtures" / "replay_results_15_10.json"
BUILD = 13533378
CLIENT_VERSION = "15,10,0,13533378"


def _raw() -> dict[str, Any]:
    return json.loads(FIXTURE.read_text())


def _constants() -> dict[str, Any]:
    return json.loads((BUNDLED_DIR / f"{BUILD}.json").read_text())


def test_parse_build_variants() -> None:
    assert parse_build("15,10,0,13533378") == BUILD
    assert parse_build("15.10.0.13533378") == BUILD
    assert parse_build("") is None
    assert parse_build("abc") is None


def test_normalize_resolves_every_player_and_passes_damage_check() -> None:
    out = normalize_results(_raw(), _constants())
    assert len(out["players"]) == 24
    assert out["damage_mismatches"] == 0
    assert out["winner_team_id"] == 1
    assert out["duration_sec"] == 771
    me = next(p for p in out["players"] if p["account_db_id"] == out["uploader_account_db_id"])
    assert me["damage"] == 44644
    assert me["damage_breakdown"] == {"he": 30160, "torpedo": 12853, "fire": 1631}
    assert (me["shots_main"], me["hits_main"]) == (146, 65)
    assert me["frags"] == 2 and me["survived"] is False and me["life_time_sec"] == 327
    assert me["ribbons"]["main_caliber"] == 65
    assert out["private"][str(me["account_db_id"])] == {"credits": 215810, "xp": 1839}
    # Aggregate bomb damage is counted once (not again via its _avia/_airsupport variants).
    cv = next(p for p in out["players"] if p["damage_breakdown"].get("aircraft"))
    assert sum(cv["damage_breakdown"].values()) == cv["damage"]


def test_shifted_layout_is_rejected() -> None:
    constants = _constants()
    shifted = {k: v + 1 for k, v in constants["CLIENT_PUBLIC_RESULTS_INDICES"].items()}
    constants["CLIENT_PUBLIC_RESULTS_INDICES"] = shifted
    with pytest.raises(ReplayResultsError):
        normalize_results(_raw(), constants)


@pytest.mark.asyncio
async def test_constants_store_falls_back_to_bundled_when_offline(tmp_path: Path) -> None:
    store = ReplayConstantsStore(tmp_path, base_url="https://constants.test")
    with respx.mock:
        respx.get(url__startswith="https://constants.test/").mock(return_value=httpx.Response(404))
        data, used = await store.get(BUILD + 5)
    assert used == BUILD
    assert "CLIENT_PUBLIC_RESULTS_INDICES" in data


@pytest.mark.asyncio
async def test_constants_store_fetches_and_caches_new_build(tmp_path: Path) -> None:
    store = ReplayConstantsStore(tmp_path, base_url="https://constants.test")
    new_build = BUILD + 100
    with respx.mock:
        route = respx.get(f"https://constants.test/data/versions/{new_build}.json").mock(
            return_value=httpx.Response(200, json={**_constants(), "EXTRA": [1, 2, 3]})
        )
        data, used = await store.get(new_build)
        assert route.called
    assert used == new_build and "EXTRA" not in data
    assert (tmp_path / f"{new_build}.json").exists()


def _player_doc(row: dict[str, Any], *, team: str, is_self: bool, hidden: bool) -> dict[str, Any]:
    return {
        "team": team,
        "relation": 0 if is_self else (1 if team == "friendly" else 2),
        "is_self": is_self,
        "is_bot": False,
        "is_guildmate": False,
        "account_id": None if hidden else row["account_db_id"],
        "nickname": row["name"],
        "clan_tag": "",
        "ship_id": row["ship_id"],
        "ship_name_zh": "",
        "ship_name_en": "",
        "ship_tier": 10,
        "ship_type": "Destroyer",
        "ship_icon": "",
        "hidden_profile": hidden,
        "predicted_rating": None if hidden else 5.0,
        "post_status": "hidden" if hidden else "pending",
        "actual_damage": None,
        "actual_rating": None,
        "rating_delta": None,
        "highlight_tags": [],
    }


def _match_doc(
    owner_id: str,
    match_id: str,
    self_row: dict[str, Any],
    rows: list[dict[str, Any]],
    hidden: str,
    *,
    started_at: int | None = None,
    status: str = "post_pending",
) -> dict[str, Any]:
    now = int(time.time())
    st = started_at if started_at is not None else now - 900
    players = [
        _player_doc(
            r,
            team="friendly" if r["team_id"] == self_row["team_id"] else "enemy",
            is_self=r["name"] == self_row["name"],
            hidden=r["name"] == hidden,
        )
        for r in rows
    ]
    return {
        "id": match_id,
        "owner_account_id": owner_id,
        "ingest_idempotency_key": f"idem_{match_id}",
        "correlation_key": f"corr_{match_id}",
        "realm": "na",
        "map_name": "spaces/35_NE_north_winter",
        "map_display_name": "35_NE_north_winter",
        "match_group": "pvp",
        "game_logic": "Domination",
        "started_at": st,
        "ended_at": None,
        "deadline_at": st + 1860,
        "status": status,
        "outcome": "unknown",
        "rating_model_version": "v1",
        "coverage": {},
        "summary": {},
        "players": players,
        "created_at": st,
        "updated_at": st,
    }


def _build_api(tmp_path: Path) -> tuple[TestClient, ApiContainer, DatabaseManager]:
    dbm = DatabaseManager(tmp_path / "replay_api.db").open()
    repo = Repository(dbm)
    accounts = AccountsRepository(dbm)
    settings = Settings(
        db_path=tmp_path / "replay_api.db",
        api_enabled=True,
        jwt_secret="test-secret-at-least-32-chars-long-for-hmac",
        registration_mode="open",
        default_guild_id="999000111",
        admin_user_ids="777000111",
        api_public_url="https://stats.example.com",
        wg_application_id="test_wg_key",
    )
    mailer = MailerService(settings, send_hook=None)
    wg = WGApiClient("test_wg_key", rate_per_sec=500.0)
    yuyuko = YuyukoRankClient("https://example.invalid", enabled=False)
    queries = QueryService(repo, wg, yuyuko)
    events = EventBus()
    auth = AuthService(settings, accounts, mailer)
    radar = RadarService(repo, accounts, wg, events, constants_cache_dir=tmp_path / "c")
    container = ApiContainer(
        settings=settings,
        repo=repo,
        accounts=accounts,
        auth=auth,
        queries=queries,
        radar=radar,
        events=events,
    )
    return TestClient(create_api_app(container)), container, dbm


@pytest.mark.asyncio
async def test_upload_applies_to_every_squadmate_and_merges_earnings(tmp_path: Path) -> None:
    dbm = DatabaseManager(tmp_path / "replay.db").open()
    repo = Repository(dbm)
    accounts = AccountsRepository(dbm)
    radar = RadarService(
        repo, accounts, WGApiClient("k", rate_per_sec=500.0), EventBus(), constants_cache_dir=tmp_path / "c"
    )
    try:
        raw = _raw()
        rows = normalize_results(raw, _constants())["players"]
        uploader = next(r for r in rows if r["account_db_id"] == raw["accountDBID"])
        mate = next(r for r in rows if r["team_id"] == uploader["team_id"] and r is not uploader)
        hidden_name = next(r["name"] for r in rows if r["team_id"] != uploader["team_id"])

        owner_a = accounts.create_email_account(
            email="a@example.com", password_hash="h", display_name="A", is_approved=True, email_verified=True
        )
        owner_b = accounts.create_email_account(
            email="b@example.com", password_hash="h", display_name="B", is_approved=True, email_verified=True
        )
        repo.bind_account(
            discord_user_id=owner_a.binding_owner_id,
            realm="na",
            account_id=uploader["account_db_id"],
            nickname=uploader["name"],
        )
        repo.bind_account(
            discord_user_id=owner_b.binding_owner_id,
            realm="na",
            account_id=mate["account_db_id"],
            nickname=mate["name"],
        )
        accounts.save_live_match(_match_doc(owner_a.id, "m_a", uploader, rows, hidden_name))
        accounts.save_live_match(_match_doc(owner_b.id, "m_b", mate, rows, hidden_name))

        out = await radar.ingest_replay_results(
            match_id="m_a", owner_account_id=owner_a.id, client_version=CLIENT_VERSION, results=raw
        )
        assert out["status"] == "completed"
        assert out["outcome"] == "win"
        assert out["coverage"]["result_source"] == "replay"

        doc_b = accounts.get_live_match_for_owner("m_b", owner_b.id)
        assert doc_b is not None and doc_b["status"] == "completed"
        assert doc_b["coverage"]["result_source"] == "replay"
        hidden_p = next(p for p in doc_b["players"] if p["nickname"] == hidden_name)
        assert hidden_p["post_status"] == "exact" and hidden_p["actual_damage"] is not None
        assert hidden_p["rating_delta"] is None
        up_b = next(p for p in doc_b["players"] if p["nickname"] == uploader["name"])
        assert (up_b["earned_xp"], up_b["earned_credits"]) == (1839, 215810)
        assert up_b["actual_damage_breakdown"]["he"] == 30160

        # Squadmate uploads their own replay of the same battle: both earnings are kept.
        raw_b = copy.deepcopy(raw)
        raw_b["accountDBID"] = mate["account_db_id"]
        init_i = _constants()["PLAYER_PRIVATE_RESULTS_INDICES"]["init_economics"]
        raw_b["privateDataList"][init_i] = [100000, 0, 0, 1200, 0]
        await radar.ingest_replay_results(
            match_id="m_b", owner_account_id=owner_b.id, client_version=CLIENT_VERSION, results=raw_b
        )
        doc_a = accounts.get_live_match_for_owner("m_a", owner_a.id)
        assert doc_a is not None
        by_name = {p["nickname"]: p for p in doc_a["players"]}
        assert by_name[uploader["name"]]["earned_xp"] == 1839
        assert (by_name[mate["name"]]["earned_xp"], by_name[mate["name"]]["earned_credits"]) == (1200, 100000)
    finally:
        dbm.close()


@pytest.mark.asyncio
async def test_upload_rejects_wrong_roster_or_uploader(tmp_path: Path) -> None:
    dbm = DatabaseManager(tmp_path / "replay_bad.db").open()
    repo = Repository(dbm)
    accounts = AccountsRepository(dbm)
    radar = RadarService(
        repo, accounts, WGApiClient("k", rate_per_sec=500.0), EventBus(), constants_cache_dir=tmp_path / "c"
    )
    try:
        raw = _raw()
        rows = normalize_results(raw, _constants())["players"]
        uploader = next(r for r in rows if r["account_db_id"] == raw["accountDBID"])
        other = next(r for r in rows if r is not uploader)
        owner = accounts.create_email_account(
            email="c@example.com", password_hash="h", display_name="C", is_approved=True, email_verified=True
        )
        accounts.save_live_match(_match_doc(owner.id, "m_short", uploader, rows[:-1], ""))
        accounts.save_live_match(_match_doc(owner.id, "m_other", other, rows, ""))
        with pytest.raises(ReplayResultsError, match="roster_mismatch"):
            await radar.ingest_replay_results(
                match_id="m_short", owner_account_id=owner.id, client_version=CLIENT_VERSION, results=raw
            )
        with pytest.raises(ReplayResultsError, match="uploader_mismatch"):
            await radar.ingest_replay_results(
                match_id="m_other", owner_account_id=owner.id, client_version=CLIENT_VERSION, results=raw
            )
    finally:
        dbm.close()


@pytest.mark.asyncio
async def test_forged_or_unbound_uploader_does_not_share_or_overwrite(tmp_path: Path) -> None:
    dbm = DatabaseManager(tmp_path / "replay_forge.db").open()
    repo = Repository(dbm)
    accounts = AccountsRepository(dbm)
    radar = RadarService(
        repo, accounts, WGApiClient("k", rate_per_sec=500.0), EventBus(), constants_cache_dir=tmp_path / "c"
    )
    try:
        raw = _raw()
        const = _constants()
        rows = normalize_results(raw, const)["players"]
        uploader = next(r for r in rows if r["account_db_id"] == raw["accountDBID"])
        mate = next(r for r in rows if r["team_id"] == uploader["team_id"] and r is not uploader)

        unbound_a = accounts.create_email_account(
            email="unbound@example.com", password_hash="h", display_name="U", is_approved=True, email_verified=True
        )
        # Bound to a DIFFERENT account on a different realm -> still not verified for uploader on "na".
        repo.bind_account(
            discord_user_id=unbound_a.binding_owner_id,
            realm="eu",
            account_id=uploader["account_db_id"],
            nickname=uploader["name"],
        )
        bound_b = accounts.create_email_account(
            email="bound@example.com", password_hash="h", display_name="B", is_approved=True, email_verified=True
        )
        repo.bind_account(
            discord_user_id=bound_b.binding_owner_id,
            realm="na",
            account_id=mate["account_db_id"],
            nickname=mate["name"],
        )

        m_a = _match_doc(unbound_a.id, "m_unbound", uploader, rows, "")
        m_b = _match_doc(bound_b.id, "m_bound", mate, rows, "")
        accounts.save_live_match(m_a)
        accounts.save_live_match(m_b)

        # Unbound uploader can populate their own match doc, but NEVER shares to siblings or DB store.
        out_a = await radar.ingest_replay_results(
            match_id="m_unbound", owner_account_id=unbound_a.id, client_version=CLIENT_VERSION, results=raw
        )
        assert out_a["status"] == "completed"
        doc_b = accounts.get_live_match_for_owner("m_bound", bound_b.id)
        assert doc_b is not None and doc_b["status"] == "post_pending"
        assert accounts.get_replay_results(match_roster_key(m_a)) is None

        # Verified squadmate B uploads real results -> overwrites unbound A's doc and populates shared store.
        raw_b = copy.deepcopy(raw)
        raw_b["accountDBID"] = mate["account_db_id"]
        idx = const["CLIENT_PUBLIC_RESULTS_INDICES"]
        # Give uploader a known damage in B's genuine replay, then test A trying to overwrite it.
        await radar.ingest_replay_results(
            match_id="m_bound", owner_account_id=bound_b.id, client_version=CLIENT_VERSION, results=raw_b
        )
        genuine_dmg = next(
            p["actual_damage"]
            for p in accounts.get_live_match_for_owner("m_unbound", unbound_a.id)["players"]  # type: ignore[index]
            if p["nickname"] == uploader["name"]
        )
        assert genuine_dmg == uploader["damage"]

        # Now unbound A tries to upload forged numbers (e.g. +10000 HE damage) to overwrite existing replay rows.
        forged = copy.deepcopy(raw)
        up_key = next(
            k for k, v in forged["playersPublicInfo"].items() if v[idx["account_db_id"]] == uploader["account_db_id"]
        )
        forged["playersPublicInfo"][up_key][idx["damage"]] += 10_000
        forged["playersPublicInfo"][up_key][idx["damage_main_he"]] += 10_000

        out_after = await radar.ingest_replay_results(
            match_id="m_unbound", owner_account_id=unbound_a.id, client_version=CLIENT_VERSION, results=forged
        )
        up_after = next(p for p in out_after["players"] if p["nickname"] == uploader["name"])
        assert up_after["actual_damage"] == genuine_dmg
        doc_b_after = accounts.get_live_match_for_owner("m_bound", bound_b.id)
        assert doc_b_after is not None
        up_b_after = next(p for p in doc_b_after["players"] if p["nickname"] == uploader["name"])
        assert up_b_after["actual_damage"] == genuine_dmg
    finally:
        dbm.close()


def test_sanity_bounds_reject_negative_nonfinite_and_out_of_range() -> None:
    const = _constants()
    idx = const["CLIENT_PUBLIC_RESULTS_INDICES"]

    # Negative damage
    neg = _raw()
    first_key = next(iter(neg["playersPublicInfo"]))
    neg["playersPublicInfo"][first_key][idx["damage"]] = -1
    with pytest.raises(ReplayResultsError):
        normalize_results(neg, const)

    # Non-finite NaN / Inf
    for bad in (float("nan"), float("inf"), float("-inf")):
        nf = _raw()
        nf["playersPublicInfo"][first_key][idx["scouting_damage"]] = bad
        with pytest.raises(ReplayResultsError, match="non_finite_number"):
            normalize_results(nf, const)

    # Excessive damage (even if breakdown matches!)
    big_dmg = _raw()
    big_dmg["playersPublicInfo"][first_key][idx["damage"]] = 5_000_000
    big_dmg["playersPublicInfo"][first_key][idx["damage_main_he"]] = 5_000_000
    with pytest.raises(ReplayResultsError, match="value_out_of_bounds"):
        normalize_results(big_dmg, const)

    # Excessive frags
    big_frags = _raw()
    big_frags["playersPublicInfo"][first_key][idx["ships_killed"]] = 50
    with pytest.raises(ReplayResultsError, match="value_out_of_bounds"):
        normalize_results(big_frags, const)

    # Excessive ribbons
    big_rib = _raw()
    rib_key = next(k for k in idx if k.startswith("RIBBON_"))
    big_rib["playersPublicInfo"][first_key][idx[rib_key]] = 50_000
    with pytest.raises(ReplayResultsError, match="value_out_of_bounds"):
        normalize_results(big_rib, const)


@pytest.mark.asyncio
async def test_rematch_different_time_or_arena_not_cross_applied(tmp_path: Path) -> None:
    dbm = DatabaseManager(tmp_path / "rematch.db").open()
    repo = Repository(dbm)
    accounts = AccountsRepository(dbm)
    radar = RadarService(
        repo, accounts, WGApiClient("k", rate_per_sec=500.0), EventBus(), constants_cache_dir=tmp_path / "c"
    )
    try:
        raw_1 = _raw()
        raw_1["arenaUniqueID"] = 1001
        const = _constants()
        rows = normalize_results(raw_1, const)["players"]
        uploader = next(r for r in rows if r["account_db_id"] == raw_1["accountDBID"])
        mate = next(r for r in rows if r["team_id"] == uploader["team_id"] and r is not uploader)

        owner_a = accounts.create_email_account(
            email="ra@example.com", password_hash="h", display_name="RA", is_approved=True, email_verified=True
        )
        owner_b = accounts.create_email_account(
            email="rb@example.com", password_hash="h", display_name="RB", is_approved=True, email_verified=True
        )
        repo.bind_account(
            discord_user_id=owner_a.binding_owner_id,
            realm="na",
            account_id=uploader["account_db_id"],
            nickname=uploader["name"],
        )

        now = int(time.time())
        t0 = now - 3600
        # Match 1 at t0
        accounts.save_live_match(_match_doc(owner_a.id, "m1_a", uploader, rows, "", started_at=t0))
        # Rematch 40 min later (outside ±20 min) & 40 min earlier (both directions checked)
        accounts.save_live_match(_match_doc(owner_b.id, "m_later", mate, rows, "", started_at=t0 + 2400))
        accounts.save_live_match(_match_doc(owner_b.id, "m_earlier", mate, rows, "", started_at=t0 - 2400))
        # Same-battle sibling 5 min apart (within ±20 min)
        accounts.save_live_match(_match_doc(owner_b.id, "m1_b", mate, rows, "", started_at=t0 + 300))

        await radar.ingest_replay_results(
            match_id="m1_a", owner_account_id=owner_a.id, client_version=CLIENT_VERSION, results=raw_1
        )
        assert accounts.get_live_match_for_owner("m1_b", owner_b.id)["status"] == "completed"  # type: ignore[index]
        assert accounts.get_live_match_for_owner("m_later", owner_b.id)["status"] == "post_pending"  # type: ignore[index]
        assert accounts.get_live_match_for_owner("m_earlier", owner_b.id)["status"] == "post_pending"  # type: ignore[index]

        # Postgame poll fallback must NOT apply m1's stored results to m_later (outside ±20 min).
        with respx.mock:
            respx.get(url__startswith="https://api.worldofwarships.com/").mock(
                return_value=httpx.Response(200, json={"status": "ok", "data": {}})
            )
            await radar.process_postgame_poll("m_later", single_shot=True)
        assert (accounts.get_live_match_for_owner("m_later", owner_b.id)["coverage"] or {}).get("result_source") != "replay"  # type: ignore[index]

        # Second battle with the SAME roster 10 minutes after m1, with a DIFFERENT arenaUniqueID (2002).
        raw_2 = copy.deepcopy(raw_1)
        raw_2["arenaUniqueID"] = 2002
        idx = const["CLIENT_PUBLIC_RESULTS_INDICES"]
        up_key = next(
            k for k, v in raw_2["playersPublicInfo"].items() if v[idx["account_db_id"]] == uploader["account_db_id"]
        )
        raw_2["playersPublicInfo"][up_key][idx["damage"]] += 5000
        raw_2["playersPublicInfo"][up_key][idx["damage_main_he"]] += 5000

        accounts.save_live_match(_match_doc(owner_a.id, "m2_a", uploader, rows, "", started_at=t0 + 600))
        await radar.ingest_replay_results(
            match_id="m2_a", owner_account_id=owner_a.id, client_version=CLIENT_VERSION, results=raw_2
        )

        # Both arena_unique_id rows exist independently; m1_b was NOT overwritten by arena 2002.
        rk = match_roster_key(accounts.get_live_match_for_owner("m1_a", owner_a.id))  # type: ignore[arg-type]
        assert accounts.get_replay_results(rk, 1001) is not None
        assert accounts.get_replay_results(rk, 2002) is not None
        m1_b_after = accounts.get_live_match_for_owner("m1_b", owner_b.id)
        assert m1_b_after is not None
        up_m1b = next(p for p in m1_b_after["players"] if p["nickname"] == uploader["name"])
        assert up_m1b["actual_damage"] == uploader["damage"]

        # Ambiguous postgame poll fallback: 2 stored replays within ±20 min -> skip (do not apply).
        accounts.save_live_match(_match_doc(owner_b.id, "m_ambig", mate, rows, "", started_at=t0 + 300))
        with respx.mock:
            respx.get(url__startswith="https://api.worldofwarships.com/").mock(
                return_value=httpx.Response(200, json={"status": "ok", "data": {}})
            )
            await radar.process_postgame_poll("m_ambig", single_shot=True)
        ambig_doc = accounts.get_live_match_for_owner("m_ambig", owner_b.id)
        assert ambig_doc is not None
        assert (ambig_doc.get("coverage") or {}).get("result_source") != "replay"
    finally:
        dbm.close()


def test_http_oversize_body_413_and_malformed_fields_422(tmp_path: Path) -> None:
    client, container, dbm = _build_api(tmp_path)
    try:
        acc = container.accounts.create_email_account(
            email="http@example.com", password_hash="h", display_name="H", is_approved=True, email_verified=True
        )
        token = container.auth.issue_access_token(acc)
        headers = {"Authorization": f"Bearer {token}"}

        raw = _raw()
        rows = normalize_results(raw, _constants())["players"]
        uploader = next(r for r in rows if r["account_db_id"] == raw["accountDBID"])
        container.accounts.save_live_match(_match_doc(acc.id, "m_http", uploader, rows, ""))

        # Oversize body (> 4 MiB) -> 413
        big_payload = b'{"client_version":"15,10,0,13533378","results":{"pad":"' + (b"x" * (4 * 1024 * 1024 + 128)) + b'"}}'
        resp_big = client.post(
            "/api/v1/radar/matches/m_http/replay-results",
            content=big_payload,
            headers={**headers, "Content-Type": "application/json"},
        )
        assert resp_big.status_code == 413

        # Chunked oversize body (no Content-Length header) -> 413
        def _chunks():
            chunk = b"x" * (512 * 1024)
            yield b'{"client_version":"15,10,0,13533378","results":{"pad":"'
            for _ in range(9):
                yield chunk
            yield b'"}}'

        resp_chunked = client.post(
            "/api/v1/radar/matches/m_http/replay-results",
            content=_chunks(),
            headers={**headers, "Content-Type": "application/json"},
        )
        assert resp_chunked.status_code == 413

        # Malformed commonList: numeric -> 422 (not 500)
        bad_num = copy.deepcopy(raw)
        bad_num["commonList"] = 12345
        resp_num = client.post(
            "/api/v1/radar/matches/m_http/replay-results",
            json={"client_version": CLIENT_VERSION, "results": bad_num},
            headers=headers,
        )
        assert resp_num.status_code == 422

        # Malformed commonList: dict/object -> 422 (not 404 or 500)
        bad_obj = copy.deepcopy(raw)
        bad_obj["commonList"] = {"not": "a list"}
        resp_obj = client.post(
            "/api/v1/radar/matches/m_http/replay-results",
            json={"client_version": CLIENT_VERSION, "results": bad_obj},
            headers=headers,
        )
        assert resp_obj.status_code == 422

        # Non-finite JSON literal -> 422
        resp_nan = client.post(
            "/api/v1/radar/matches/m_http/replay-results",
            content=b'{"client_version":"15,10,0,13533378","results":{"playersPublicInfo":{"1":[NaN]}}}',
            headers={**headers, "Content-Type": "application/json"},
        )
        assert resp_nan.status_code == 422

        # Out-of-bounds frags -> 422
        bad_frags = copy.deepcopy(raw)
        idx = _constants()["CLIENT_PUBLIC_RESULTS_INDICES"]
        first_k = next(iter(bad_frags["playersPublicInfo"]))
        bad_frags["playersPublicInfo"][first_k][idx["ships_killed"]] = 99
        resp_frags = client.post(
            "/api/v1/radar/matches/m_http/replay-results",
            json={"client_version": CLIENT_VERSION, "results": bad_frags},
            headers=headers,
        )
        assert resp_frags.status_code == 422

        # Missing match -> 404
        resp_missing = client.post(
            "/api/v1/radar/matches/does_not_exist/replay-results",
            json={"client_version": CLIENT_VERSION, "results": raw},
            headers=headers,
        )
        assert resp_missing.status_code == 404
        assert resp_missing.json()["detail"] == "match_not_found"
    finally:
        dbm.close()


@pytest.mark.asyncio
async def test_stage2_and_postgame_poll_preserve_replay_data(tmp_path: Path) -> None:
    dbm = DatabaseManager(tmp_path / "bg_race.db").open()
    repo = Repository(dbm)
    accounts = AccountsRepository(dbm)
    wg = WGApiClient("test_wg_key", rate_per_sec=500.0)
    radar = RadarService(repo, accounts, wg, EventBus(), constants_cache_dir=tmp_path / "c")
    try:
        raw = _raw()
        rows = normalize_results(raw, _constants())["players"]
        uploader = next(r for r in rows if r["account_db_id"] == raw["accountDBID"])

        owner = accounts.create_email_account(
            email="race@example.com", password_hash="h", display_name="R", is_approved=True, email_verified=True
        )
        repo.bind_account(
            discord_user_id=owner.binding_owner_id,
            realm="na",
            account_id=uploader["account_db_id"],
            nickname=uploader["name"],
        )

        # --- Case 1: Stage-2 finishes AFTER replay upload ---
        doc_s2 = _match_doc(owner.id, "m_s2", uploader, rows, "", status="live")
        accounts.save_live_match(doc_s2)

        stage2_started = asyncio.Event()
        release_stage2 = asyncio.Event()

        async def _slow_ships_stats(*args: Any, **kwargs: Any) -> list[dict[str, Any]]:
            stage2_started.set()
            await release_stage2.wait()
            return [
                {
                    "ship_id": uploader["ship_id"],
                    "pvp": {
                        "battles": 100,
                        "wins": 55,
                        "survived_battles": 40,
                        "damage_dealt": 8_000_000,
                        "frags": 110,
                        "xp": 150_000,
                        "damage_scouting": 2_000_000,
                        "art_agro": 50_000_000,
                        "torpedo_agro": 5_000_000,
                        "planes_killed": 100,
                        "main_battery": {"hits": 5000, "shots": 15000},
                    },
                }
            ]

        orig_ships = wg.get_account_ships_stats
        wg.get_account_ships_stats = _slow_ships_stats  # type: ignore[method-assign]
        try:
            stage2_task = asyncio.create_task(radar._run_stage2("m_s2", owner.id, lang="en"))
            await stage2_started.wait()
            # Replay arrives while Stage-2 is awaiting WG API!
            await radar.ingest_replay_results(
                match_id="m_s2", owner_account_id=owner.id, client_version=CLIENT_VERSION, results=raw, lang="en"
            )
            release_stage2.set()
            await stage2_task
        finally:
            wg.get_account_ships_stats = orig_ships  # type: ignore[method-assign]

        saved_s2 = accounts.get_live_match_for_owner("m_s2", owner.id)
        assert saved_s2 is not None
        assert saved_s2["status"] == "completed"
        assert saved_s2["outcome"] == "win"
        assert saved_s2["coverage"]["result_source"] == "replay"
        assert saved_s2["coverage"]["battle_duration_sec"] == 771
        up_s2 = next(p for p in saved_s2["players"] if p["nickname"] == uploader["name"])
        assert up_s2["post_source"] == "replay"
        assert up_s2["actual_damage"] == uploader["damage"]
        assert (up_s2["earned_xp"], up_s2["earned_credits"]) == (1839, 215810)

        # --- Case 2: WG postgame poll finishes AFTER replay upload ---
        now = int(time.time())
        doc_poll = _match_doc(owner.id, "m_poll", uploader, rows, "", started_at=now - 600, status="post_pending")
        for p in doc_poll["players"]:
            p["last_battle_time"] = now - 3600
            p["pre_account_battles"] = 100
            p["pre_ship_snapshot"] = {
                "battles": 100,
                "wins": 55,
                "survived_battles": 40,
                "damage_dealt": 8_000_000,
                "frags": 110,
                "xp": 150_000,
                "damage_scouting": 2_000_000,
                "art_agro": 50_000_000,
                "torpedo_agro": 5_000_000,
                "planes_killed": 100,
                "main_hits": 5000,
                "main_shots": 15000,
            }
        accounts.save_live_match(doc_poll)

        raw_poll = copy.deepcopy(raw)
        raw_poll["arenaUniqueID"] = 9001

        async def _intercept_info_batch(*args: Any, **kwargs: Any) -> dict[int, dict[str, Any]]:
            # Simulate replay upload completing mid-poll!
            await radar.ingest_replay_results(
                match_id="m_poll", owner_account_id=owner.id, client_version=CLIENT_VERSION, results=raw_poll, lang="en"
            )
            return {
                uploader["account_db_id"]: {
                    "account_id": uploader["account_db_id"],
                    "last_battle_time": now - 540,
                    "hidden_profile": False,
                    "statistics": {"pvp": {"battles": 101}},
                }
            }

        async def _wg_diff_ship(*args: Any, **kwargs: Any) -> list[dict[str, Any]]:
            return [
                {
                    "ship_id": uploader["ship_id"],
                    "pvp": {
                        "battles": 101,
                        "wins": 55,  # WG says loss, damage=999 (must NOT overwrite replay!)
                        "survived_battles": 40,
                        "damage_dealt": 8_000_999,
                        "frags": 110,
                        "xp": 150_100,
                        "damage_scouting": 2_000_000,
                        "art_agro": 50_000_000,
                        "torpedo_agro": 5_000_000,
                        "planes_killed": 100,
                        "main_battery": {"hits": 5000, "shots": 15000},
                    },
                }
            ]

        orig_info = wg.get_accounts_info_batch
        wg.get_accounts_info_batch = _intercept_info_batch  # type: ignore[method-assign]
        wg.get_account_ships_stats = _wg_diff_ship  # type: ignore[method-assign]
        try:
            done = await radar.process_postgame_poll("m_poll", single_shot=False, lang="en")
            assert done is True
        finally:
            wg.get_accounts_info_batch = orig_info  # type: ignore[method-assign]
            wg.get_account_ships_stats = orig_ships  # type: ignore[method-assign]

        saved_poll = accounts.get_live_match_for_owner("m_poll", owner.id)
        assert saved_poll is not None
        assert saved_poll["status"] == "completed"
        assert saved_poll["outcome"] == "win"
        assert saved_poll["coverage"]["result_source"] == "replay"
        assert saved_poll["coverage"]["battle_duration_sec"] == 771
        up_poll = next(p for p in saved_poll["players"] if p["nickname"] == uploader["name"])
        assert up_poll["post_source"] == "replay"
        assert up_poll["actual_damage"] == uploader["damage"]
        assert up_poll["earned_credits"] == 215810
    finally:
        dbm.close()


@pytest.mark.asyncio
async def test_enemy_owner_gets_no_earnings_in_http_and_ws(tmp_path: Path) -> None:
    client, container, dbm = _build_api(tmp_path)
    try:
        raw = _raw()
        const = _constants()
        rows = normalize_results(raw, const)["players"]
        uploader = next(r for r in rows if r["account_db_id"] == raw["accountDBID"])
        ally = next(r for r in rows if r["team_id"] == uploader["team_id"] and r is not uploader)
        enemy = next(r for r in rows if r["team_id"] != uploader["team_id"])

        owner_a = container.accounts.create_email_account(
            email="team_a@example.com", password_hash="h", display_name="A", is_approved=True, email_verified=True
        )
        owner_ally = container.accounts.create_email_account(
            email="team_ally@example.com", password_hash="h", display_name="Ally", is_approved=True, email_verified=True
        )
        owner_enemy = container.accounts.create_email_account(
            email="team_enemy@example.com", password_hash="h", display_name="E", is_approved=True, email_verified=True
        )
        container.repo.bind_account(
            discord_user_id=owner_a.binding_owner_id,
            realm="na",
            account_id=uploader["account_db_id"],
            nickname=uploader["name"],
        )
        container.repo.bind_account(
            discord_user_id=owner_enemy.binding_owner_id,
            realm="na",
            account_id=enemy["account_db_id"],
            nickname=enemy["name"],
        )

        container.accounts.save_live_match(_match_doc(owner_a.id, "m_a", uploader, rows, ""))
        container.accounts.save_live_match(_match_doc(owner_ally.id, "m_ally", ally, rows, ""))
        container.accounts.save_live_match(_match_doc(owner_enemy.id, "m_enemy", enemy, rows, ""))

        async with (
            container.events.subscribe(owner_enemy.id) as enemy_q,
            container.events.subscribe(owner_ally.id) as ally_q,
        ):
            await container.radar.ingest_replay_results(
                match_id="m_a", owner_account_id=owner_a.id, client_version=CLIENT_VERSION, results=raw
            )

            # Ally receives uploader's earnings on WS
            ally_ev = ally_q.get_nowait()
            ally_up = next(p for p in ally_ev["match"]["players"] if p["nickname"] == uploader["name"])
            assert (ally_up["earned_xp"], ally_up["earned_credits"]) == (1839, 215810)

            # Enemy receives replay stats on WS, but NO earnings for the opponent!
            enemy_ev = enemy_q.get_nowait()
            enemy_up = next(p for p in enemy_ev["match"]["players"] if p["nickname"] == uploader["name"])
            assert enemy_up["post_source"] == "replay"
            assert enemy_up["actual_damage"] == uploader["damage"]
            assert "earned_xp" not in enemy_up
            assert "earned_credits" not in enemy_up

            # Enemy also gets NO earnings via HTTP GET /matches/{id}
            enemy_token = container.auth.issue_access_token(owner_enemy)
            resp_get = client.get(
                "/api/v1/radar/matches/m_enemy",
                headers={"Authorization": f"Bearer {enemy_token}"},
            )
            assert resp_get.status_code == 200
            http_up = next(p for p in resp_get.json()["match"]["players"] if p["nickname"] == uploader["name"])
            assert "earned_xp" not in http_up
            assert "earned_credits" not in http_up

            # Enemy uploads their own replay -> enemy gets own earnings, still no opponent earnings;
            # uploader gets own earnings, no enemy earnings!
            raw_e = copy.deepcopy(raw)
            raw_e["accountDBID"] = enemy["account_db_id"]
            init_i = const["PLAYER_PRIVATE_RESULTS_INDICES"]["init_economics"]
            raw_e["privateDataList"][init_i] = [95000, 0, 0, 1111, 0]
            resp_post_e = client.post(
                "/api/v1/radar/matches/m_enemy/replay-results",
                json={"client_version": CLIENT_VERSION, "results": raw_e},
                headers={"Authorization": f"Bearer {enemy_token}"},
            )
            assert resp_post_e.status_code == 200
            e_players = {p["nickname"]: p for p in resp_post_e.json()["match"]["players"]}
            assert (e_players[enemy["name"]]["earned_xp"], e_players[enemy["name"]]["earned_credits"]) == (1111, 95000)
            assert "earned_xp" not in e_players[uploader["name"]]
            assert "earned_credits" not in e_players[uploader["name"]]

            # Uploader A does NOT see enemy's earnings either
            a_doc = container.accounts.get_live_match_for_owner("m_a", owner_a.id)
            assert a_doc is not None
            a_players = {p["nickname"]: p for p in a_doc["players"]}
            assert a_players[uploader["name"]]["earned_xp"] == 1839
            assert "earned_xp" not in a_players[enemy["name"]]
            assert "earned_credits" not in a_players[enemy["name"]]
    finally:
        dbm.close()


@pytest.mark.asyncio
async def test_concurrent_squadmate_uploads_preserve_all_earnings(tmp_path: Path) -> None:
    dbm = DatabaseManager(tmp_path / "concurrent.db").open()
    repo = Repository(dbm)
    accounts = AccountsRepository(dbm)
    radar = RadarService(
        repo, accounts, WGApiClient("k", rate_per_sec=500.0), EventBus(), constants_cache_dir=tmp_path / "c"
    )
    try:
        raw = _raw()
        const = _constants()
        rows = normalize_results(raw, const)["players"]
        uploader = next(r for r in rows if r["account_db_id"] == raw["accountDBID"])
        mates = [r for r in rows if r["team_id"] == uploader["team_id"]][:4]
        init_i = const["PLAYER_PRIVATE_RESULTS_INDICES"]["init_economics"]

        owners = []
        payloads = []
        for idx_m, m in enumerate(mates):
            acc = accounts.create_email_account(
                email=f"sq{idx_m}@example.com",
                password_hash="h",
                display_name=f"S{idx_m}",
                is_approved=True,
                email_verified=True,
            )
            repo.bind_account(
                discord_user_id=acc.binding_owner_id,
                realm="na",
                account_id=m["account_db_id"],
                nickname=m["name"],
            )
            mid = f"m_sq_{idx_m}"
            accounts.save_live_match(_match_doc(acc.id, mid, m, rows, ""))
            r_copy = copy.deepcopy(raw)
            r_copy["accountDBID"] = m["account_db_id"]
            r_copy["privateDataList"][init_i] = [100_000 + idx_m * 10_000, 0, 0, 1_000 + idx_m * 100, 0]
            owners.append((acc, mid, m))
            payloads.append(r_copy)

        await asyncio.gather(
            *(
                radar.ingest_replay_results(
                    match_id=mid,
                    owner_account_id=acc.id,
                    client_version=CLIENT_VERSION,
                    results=payload,
                )
                for (acc, mid, _), payload in zip(owners, payloads, strict=True)
            )
        )

        # Every single squadmate's earnings must survive in BOTH radar_replay_results AND every squadmate's match doc!
        rk = match_roster_key(accounts.get_live_match_for_owner(owners[0][1], owners[0][0].id))  # type: ignore[arg-type]
        stored = accounts.get_replay_results(rk, int(raw["arenaUniqueID"]))
        assert stored is not None
        for idx_m, (_, _, m) in enumerate(owners):
            assert stored["private"][str(m["account_db_id"])] == {
                "credits": 100_000 + idx_m * 10_000,
                "xp": 1_000 + idx_m * 100,
            }

        for acc, mid, _ in owners:
            doc = accounts.get_live_match_for_owner(mid, acc.id)
            assert doc is not None
            by_name = {p["nickname"]: p for p in doc["players"]}
            for idx_m, (_, _, m) in enumerate(owners):
                assert by_name[m["name"]]["earned_credits"] == 100_000 + idx_m * 10_000
                assert by_name[m["name"]]["earned_xp"] == 1_000 + idx_m * 100
    finally:
        dbm.close()


def test_schema_v5_to_v6_migration_preserves_replay_results(tmp_path: Path) -> None:
    db_path = tmp_path / "v5.db"
    conn = sqlite3.connect(str(db_path))
    for stmt in (*MIGRATION_V1_SQL, *MIGRATION_V2_SQL, *MIGRATION_V3_SQL, *MIGRATION_V4_SQL, *MIGRATION_V5_SQL):
        conn.execute(stmt)
    now = int(time.time())
    conn.execute(
        """
        INSERT INTO radar_replay_results (
            roster_key, realm, arena_unique_id, game_build, constants_build, results_json, created_at, updated_at
        ) VALUES ('rk1', 'na', 42, 13533378, 13533378, '{"arena_unique_id":42}', ?, ?)
        """,
        (now - 100, now - 100),
    )
    conn.execute("PRAGMA user_version = 5")
    conn.commit()
    conn.close()

    dbm = DatabaseManager(db_path).open()
    try:
        accounts = AccountsRepository(dbm)
        row = accounts.get_replay_results("rk1", 42)
        assert row == {"arena_unique_id": 42}
        # Can now store a second arena_unique_id under the same roster_key!
        accounts.save_replay_results(
            "rk1",
            realm="na",
            arena_unique_id=99,
            game_build=13533378,
            constants_build=13533378,
            results={"arena_unique_id": 99},
            match_started_at=now,
        )
        assert accounts.get_replay_results("rk1", 42) == {"arena_unique_id": 42}
        assert accounts.get_replay_results("rk1", 99) == {"arena_unique_id": 99}
    finally:
        dbm.close()
