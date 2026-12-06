"""Replay battle-results ingestion: field-name resolution, sanity checks, cross-squad sharing."""

from __future__ import annotations

import asyncio
import copy
import json
import sqlite3
import time
from pathlib import Path
from typing import Any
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
from wows_bot.i18n import I18n
from wows_bot.services.auth import AuthService
from wows_bot.services.events import EventBus
from wows_bot.services.mailer import MailerService
from wows_bot.services.queries import QueryService
from wows_bot.services.radar import RadarService, apply_replay_results, match_roster_key
from wows_bot.services.replay_results import (
    BUNDLED_DIR,
    MAX_CONSTANTS_BYTES,
    MAX_FAILED_CACHE_ENTRIES,
    MAX_PLAYER_HEALTH,
    NORMALIZATION_VERSION,
    V2_PLAYER_BACKFILL_FIELDS,
    ReplayConflictError,
    ReplayConstantsStore,
    ReplayResultsError,
    merge_results,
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
    assert parse_build("15,10,0,1000000") == 1_000_000
    assert parse_build("15,10,0,99999999") == 99_999_999
    assert parse_build("15,10,0,999999") is None
    assert parse_build("15,10,0,100000000") is None
    assert parse_build("15,10,0,-13533378") is None
    assert parse_build("15,10,0,1_000_000") is None
    assert parse_build("") is None
    assert parse_build(None) is None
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


def test_asw_airstrike_adbomb_and_dbomb_airsupport_not_double_counted() -> None:
    """WoWS reports ASW airstrike damage identically in both `damage_adbomb` and `damage_dbomb_airsupport`
    (and likewise for `received_damage_*`), while `received_damage_dbomb` is ship-dropped depth charges.
    """
    raw = _raw()
    consts = _constants()
    idx = consts["CLIENT_PUBLIC_RESULTS_INDICES"]
    baseline = normalize_results(_raw(), consts)
    base_by_id = {p["account_db_id"]: p for p in baseline["players"]}

    # Mutate 8 players (>= 33% > MAX_MISMATCH_RATIO) to deal ASW airstrike damage in both alias fields,
    # also add ship-dropped depth-charge splash damage on player 0 to test combining both sources,
    # and mutate one submarine-like target to take both ASW airstrike + ship-dropped depth charge damage.
    rows = list(raw["playersPublicInfo"].values())
    mutated_ids: list[int] = []
    for i in range(8):
        row = rows[i]
        mutated_ids.append(int(row[idx["account_db_id"]]))
        row[idx["damage_adbomb"]] = 4165
        row[idx["damage_dbomb_airsupport"]] = 4165
        extra_splash = 3000 if i == 0 else 0
        if extra_splash:
            row[idx["damage_dbomb_splash"]] = int(row[idx["damage_dbomb_splash"]]) + extra_splash
        row[idx["damage"]] = int(row[idx["damage"]]) + 4165 + extra_splash

    sub_row = rows[8]
    sub_id = int(sub_row[idx["account_db_id"]])
    sub_row[idx["received_damage_adbomb"]] = 4165
    sub_row[idx["received_damage_dbomb_airsupport"]] = 4165
    sub_row[idx["received_damage_dbomb"]] = 12064
    base_recv_before = int(base_by_id[sub_id]["damage_received"])

    out = normalize_results(raw, consts)
    assert out["damage_mismatches"] == 0
    out_by_id = {p["account_db_id"]: p for p in out["players"]}
    for i, acc_id in enumerate(mutated_ids):
        p = out_by_id[acc_id]
        base_p = base_by_id[acc_id]
        expected_dc_delta = 4165 + (3000 if i == 0 else 0)
        assert sum(p["damage_breakdown"].values()) == p["damage"]
        assert p["damage_breakdown"].get("depth_charge", 0) == (
            base_p["damage_breakdown"].get("depth_charge", 0) + expected_dc_delta
        )
        assert p["damage_breakdown"].get("aircraft", 0) == base_p["damage_breakdown"].get("aircraft", 0)
    # Submarine received both ASW airstrike (4165, counted once) AND ship-dropped depth charge (12064)
    assert out_by_id[sub_id]["damage_received"] == base_recv_before + 4165 + 12064

    # Fallback when a build omits `damage_adbomb`/`received_damage_adbomb`: keep `*_dbomb_airsupport`
    consts_legacy = copy.deepcopy(consts)
    consts_legacy["CLIENT_PUBLIC_RESULTS_INDICES"].pop("damage_adbomb", None)
    consts_legacy["CLIENT_PUBLIC_RESULTS_INDICES"].pop("received_damage_adbomb", None)
    out_legacy = normalize_results(raw, consts_legacy)
    assert out_legacy["damage_mismatches"] == 0
    legacy_by_id = {p["account_db_id"]: p for p in out_legacy["players"]}
    for i, acc_id in enumerate(mutated_ids):
        p = legacy_by_id[acc_id]
        base_p = base_by_id[acc_id]
        expected_dc_delta = 4165 + (3000 if i == 0 else 0)
        assert p["damage_breakdown"].get("depth_charge", 0) == (
            base_p["damage_breakdown"].get("depth_charge", 0) + expected_dc_delta
        )
        assert p["damage_breakdown"].get("aircraft", 0) == base_p["damage_breakdown"].get("aircraft", 0)
    assert legacy_by_id[sub_id]["damage_received"] == base_recv_before + 4165 + 12064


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
    assert (tmp_path / "v2" / f"{new_build}.json").exists()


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


def _build_api(tmp_path: Path, *, compact_history: bool = False) -> tuple[TestClient, ApiContainer, DatabaseManager]:
    dbm = DatabaseManager(tmp_path / "replay_api.db", compact_history=compact_history).open()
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

        # Unbound uploader can populate their own match doc, but NEVER shares to siblings or DB store
        # and receives NO private earnings (no verified exclusive binding on match realm).
        out_a = await radar.ingest_replay_results(
            match_id="m_unbound", owner_account_id=unbound_a.id, client_version=CLIENT_VERSION, results=raw
        )
        assert out_a["status"] == "completed"
        up_a = next(p for p in out_a["players"] if p["nickname"] == uploader["name"])
        assert "earned_xp" not in up_a
        assert "earned_credits" not in up_a
        doc_b = accounts.get_live_match_for_owner("m_bound", bound_b.id)
        assert doc_b is not None and doc_b["status"] == "post_pending"
        assert accounts.get_replay_results(match_roster_key(m_a)) is None

        # Verified squadmate B uploads real results -> populates shared store and B's own doc,
        # while unbound A's doc is NOT shared to (no exclusive binding on "na").
        raw_b = copy.deepcopy(raw)
        raw_b["accountDBID"] = mate["account_db_id"]
        idx = const["CLIENT_PUBLIC_RESULTS_INDICES"]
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
        repo.bind_account(
            discord_user_id=owner_b.binding_owner_id,
            realm="na",
            account_id=mate["account_db_id"],
            nickname=mate["name"],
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
@pytest.mark.parametrize("compact_history", [False, True])
async def test_enemy_owner_gets_no_earnings_in_http_and_ws(tmp_path: Path, compact_history: bool) -> None:
    client, container, dbm = _build_api(tmp_path, compact_history=compact_history)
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
            discord_user_id=owner_ally.binding_owner_id,
            realm="na",
            account_id=ally["account_db_id"],
            nickname=ally["name"],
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

            # Verified ally receives uploader's earnings on WS
            ally_ev = ally_q.get_nowait()
            ally_up = next(p for p in ally_ev["match"]["players"] if p["nickname"] == uploader["name"])
            assert (ally_up["earned_xp"], ally_up["earned_credits"]) == (1839, 215810)

            # Enemy does NOT receive uploader's replay on WS or in DB (squadmate-only sharing)
            assert enemy_q.empty()
            enemy_doc_before = container.accounts.get_live_match_for_owner("m_enemy", owner_enemy.id)
            assert enemy_doc_before is not None
            assert enemy_doc_before["status"] == "post_pending"
            assert (enemy_doc_before.get("coverage") or {}).get("result_source") != "replay"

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

            # Enemy receives WS event for their own upload, still with NO opponent earnings
            enemy_ev = enemy_q.get_nowait()
            enemy_up = next(p for p in enemy_ev["match"]["players"] if p["nickname"] == uploader["name"])
            assert enemy_up["post_source"] == "replay"
            assert enemy_up["actual_damage"] == uploader["damage"]
            assert "earned_xp" not in enemy_up
            assert "earned_credits" not in enemy_up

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
@pytest.mark.parametrize("compact_history", [False, True])
async def test_concurrent_squadmate_uploads_preserve_all_earnings(tmp_path: Path, compact_history: bool) -> None:
    dbm = DatabaseManager(tmp_path / "concurrent.db", compact_history=compact_history).open()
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


@pytest.mark.asyncio
async def test_exclusive_bindings_api_409_and_discord_bot_rejects(tmp_path: Path) -> None:
    client, container, dbm = _build_api(tmp_path)
    try:
        owner_1 = container.accounts.create_email_account(
            email="bind1@example.com", password_hash="h", display_name="B1", is_approved=True, email_verified=True
        )
        owner_2 = container.accounts.create_email_account(
            email="bind2@example.com", password_hash="h", display_name="B2", is_approved=True, email_verified=True
        )
        tok1 = container.auth.issue_access_token(owner_1)
        tok2 = container.auth.issue_access_token(owner_2)

        with respx.mock:
            respx.get("https://api.worldofwarships.com/wows/account/list/").mock(
                return_value=httpx.Response(
                    200,
                    json={"status": "ok", "data": [{"account_id": 555001, "nickname": "ExclusiveCap"}]},
                )
            )
            # First owner binds -> 200
            r1 = client.post(
                "/api/v1/bindings",
                json={"realm": "na", "nickname": "ExclusiveCap"},
                headers={"Authorization": f"Bearer {tok1}"},
            )
            assert r1.status_code == 200

            # Same owner re-binding own account -> 200
            r1_again = client.post(
                "/api/v1/bindings",
                json={"realm": "na", "nickname": "ExclusiveCap"},
                headers={"Authorization": f"Bearer {tok1}"},
            )
            assert r1_again.status_code == 200

            # Second owner binding the same (realm, account_id) -> 409 account_already_bound
            r2 = client.post(
                "/api/v1/bindings",
                json={"realm": "na", "nickname": "ExclusiveCap"},
                headers={"Authorization": f"Bearer {tok2}"},
            )
            assert r2.status_code == 409
            assert r2.json()["detail"] == "account_already_bound"
            assert container.repo.list_bindings(owner_2.binding_owner_id) == []

        # Discord bot `wws bind` path also rejects a different owner with localized zh/en message
        wg_mock = MagicMock()
        wg_mock.search_account = AsyncMock(
            return_value=[{"account_id": 555001, "nickname": "ExclusiveCap"}]
        )
        i18n = I18n(container.settings.locales_dir)
        bot = WoWSDiscordBot(
            settings=container.settings,
            repo=container.repo,
            wg=wg_mock,
            yuyuko_rank=MagicMock(),
            renderer=MagicMock(),
            i18n=i18n,
        )
        bot._safe_reply = AsyncMock()  # type: ignore[method-assign]

        msg = MagicMock(spec=discord.Message)
        msg.guild = None
        msg.channel = MagicMock()
        msg.channel.id = 12345
        msg.author = MagicMock()
        msg.author.id = 999888777

        await bot._dispatch(msg, "bind na ExclusiveCap", "999888777", None, None, "en")
        assert container.repo.list_bindings("999888777") == []
        en_reply = bot._safe_reply.call_args.args[1]
        assert en_reply == i18n.t("bot.bind_already_bound", lang="en", realm="NA", nickname="ExclusiveCap")

        bot._safe_reply.reset_mock()
        await bot._dispatch(msg, "bind na ExclusiveCap", "999888777", None, None, "zh")
        zh_reply = bot._safe_reply.call_args.args[1]
        assert zh_reply == i18n.t("bot.bind_already_bound", lang="zh", realm="美服", nickname="ExclusiveCap")
        assert container.repo.list_bindings("999888777") == []
    finally:
        dbm.close()


@pytest.mark.asyncio
async def test_duplicate_bound_uploader_applies_self_only(tmp_path: Path) -> None:
    dbm = DatabaseManager(tmp_path / "dup_bind.db").open()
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

        owner_a = accounts.create_email_account(
            email="dupa@example.com", password_hash="h", display_name="A", is_approved=True, email_verified=True
        )
        owner_dup = accounts.create_email_account(
            email="dupx@example.com", password_hash="h", display_name="X", is_approved=True, email_verified=True
        )
        owner_b = accounts.create_email_account(
            email="dupb@example.com", password_hash="h", display_name="B", is_approved=True, email_verified=True
        )
        # Simulate pre-existing duplicate binding in DB for uploader's WG account
        repo.bind_account(
            discord_user_id=owner_a.binding_owner_id,
            realm="na",
            account_id=uploader["account_db_id"],
            nickname=uploader["name"],
        )
        now = int(time.time())
        with dbm.db.transaction() as tx:
            tx.execute(
                """
                INSERT INTO user_bindings (
                    discord_user_id, realm, account_id, nickname, is_default, created_at, updated_at
                ) VALUES (?, 'na', ?, ?, 1, ?, ?)
                """,
                [owner_dup.binding_owner_id, uploader["account_db_id"], uploader["name"], now, now],
            )
        repo.bind_account(
            discord_user_id=owner_b.binding_owner_id,
            realm="na",
            account_id=mate["account_db_id"],
            nickname=mate["name"],
        )

        m_a = _match_doc(owner_a.id, "m_dup_a", uploader, rows, "")
        m_b = _match_doc(owner_b.id, "m_dup_b", mate, rows, "")
        accounts.save_live_match(m_a)
        accounts.save_live_match(m_b)

        out = await radar.ingest_replay_results(
            match_id="m_dup_a", owner_account_id=owner_a.id, client_version=CLIENT_VERSION, results=raw
        )
        # Self doc updated, but NO earnings (binding is not exclusive)
        assert out["status"] == "completed"
        up_self = next(p for p in out["players"] if p["nickname"] == uploader["name"])
        assert "earned_xp" not in up_self
        assert "earned_credits" not in up_self

        # Sibling NOT updated and shared store NOT populated
        doc_b = accounts.get_live_match_for_owner("m_dup_b", owner_b.id)
        assert doc_b is not None and doc_b["status"] == "post_pending"
        assert accounts.get_replay_results(match_roster_key(m_a)) is None
    finally:
        dbm.close()


@pytest.mark.asyncio
async def test_sibling_sharing_and_postgame_fallback_require_verified_same_team(tmp_path: Path) -> None:
    dbm = DatabaseManager(tmp_path / "squad_only.db").open()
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
        enemy = next(r for r in rows if r["team_id"] != uploader["team_id"])

        owner_a = accounts.create_email_account(
            email="sq_a@example.com", password_hash="h", display_name="A", is_approved=True, email_verified=True
        )
        owner_mate = accounts.create_email_account(
            email="sq_m@example.com", password_hash="h", display_name="M", is_approved=True, email_verified=True
        )
        owner_enemy = accounts.create_email_account(
            email="sq_e@example.com", password_hash="h", display_name="E", is_approved=True, email_verified=True
        )
        owner_unbound = accounts.create_email_account(
            email="sq_u@example.com", password_hash="h", display_name="U", is_approved=True, email_verified=True
        )

        repo.bind_account(
            discord_user_id=owner_a.binding_owner_id,
            realm="na",
            account_id=uploader["account_db_id"],
            nickname=uploader["name"],
        )
        repo.bind_account(
            discord_user_id=owner_mate.binding_owner_id,
            realm="na",
            account_id=mate["account_db_id"],
            nickname=mate["name"],
        )
        repo.bind_account(
            discord_user_id=owner_enemy.binding_owner_id,
            realm="na",
            account_id=enemy["account_db_id"],
            nickname=enemy["name"],
        )

        now = int(time.time())
        t0 = now - 600
        accounts.save_live_match(_match_doc(owner_a.id, "m_a", uploader, rows, "", started_at=t0))
        accounts.save_live_match(_match_doc(owner_mate.id, "m_mate", mate, rows, "", started_at=t0))
        # Enemy forges client-supplied team="friendly" / is_self=mate in their match doc — must STILL be rejected!
        forged_enemy_doc = _match_doc(owner_enemy.id, "m_enemy", mate, rows, "", started_at=t0)
        accounts.save_live_match(forged_enemy_doc)
        # Unbound owner also claims mate as is_self — must STILL be rejected!
        accounts.save_live_match(_match_doc(owner_unbound.id, "m_unbound", mate, rows, "", started_at=t0))

        await radar.ingest_replay_results(
            match_id="m_a", owner_account_id=owner_a.id, client_version=CLIENT_VERSION, results=raw
        )

        assert accounts.get_live_match_for_owner("m_mate", owner_mate.id)["status"] == "completed"  # type: ignore[index]
        assert accounts.get_live_match_for_owner("m_enemy", owner_enemy.id)["status"] == "post_pending"  # type: ignore[index]
        assert accounts.get_live_match_for_owner("m_unbound", owner_unbound.id)["status"] == "post_pending"  # type: ignore[index]

        # Postgame-poll fallback enforces the same rule:
        # verified squadmate gets stored results, while enemy & unbound owners do NOT.
        accounts.save_live_match(_match_doc(owner_mate.id, "m_mate_late", mate, rows, "", started_at=t0 + 60))
        accounts.save_live_match(_match_doc(owner_enemy.id, "m_enemy_late", mate, rows, "", started_at=t0 + 60))
        accounts.save_live_match(_match_doc(owner_unbound.id, "m_unbound_late", mate, rows, "", started_at=t0 + 60))

        with respx.mock:
            respx.get(url__startswith="https://api.worldofwarships.com/").mock(
                return_value=httpx.Response(200, json={"status": "ok", "data": {}})
            )
            await radar.process_postgame_poll("m_mate_late", single_shot=True)
            await radar.process_postgame_poll("m_enemy_late", single_shot=True)
            await radar.process_postgame_poll("m_unbound_late", single_shot=True)

        mate_late = accounts.get_live_match_for_owner("m_mate_late", owner_mate.id)
        enemy_late = accounts.get_live_match_for_owner("m_enemy_late", owner_enemy.id)
        unbound_late = accounts.get_live_match_for_owner("m_unbound_late", owner_unbound.id)
        assert mate_late is not None and (mate_late.get("coverage") or {}).get("result_source") == "replay"
        assert enemy_late is not None and (enemy_late.get("coverage") or {}).get("result_source") != "replay"
        assert unbound_late is not None and (unbound_late.get("coverage") or {}).get("result_source") != "replay"
    finally:
        dbm.close()


def test_owner_without_verified_self_row_gets_no_earnings() -> None:
    raw = _raw()
    norm = normalize_results(raw, _constants())
    rows = norm["players"]
    uploader = next(r for r in rows if r["account_db_id"] == raw["accountDBID"])
    enemy = next(r for r in rows if r["team_id"] != uploader["team_id"])

    # Case 1: No is_self row at all (self_row is None) and all players marked team="friendly", no verified binding
    doc_no_self = _match_doc("owner_x", "m_noself", uploader, rows, "")
    for p in doc_no_self["players"]:
        p["is_self"] = False
        p["team"] = "friendly"
    changed = apply_replay_results(
        doc_no_self,
        norm,
        expected_map={},
        ships_meta={},
        pop_baselines=None,
        owner_exclusive_account_ids=set(),
    )
    assert changed is True
    for p in doc_no_self["players"]:
        assert "earned_xp" not in p
        assert "earned_credits" not in p

    # Case 2: Owner bound to enemy team, but match doc forges team="friendly" on uploader -> still NO earnings for uploader
    doc_forged = _match_doc("owner_e", "m_forged", uploader, rows, "")
    for p in doc_forged["players"]:
        p["team"] = "friendly"
    apply_replay_results(
        doc_forged,
        norm,
        expected_map={},
        ships_meta={},
        pop_baselines=None,
        owner_exclusive_account_ids={enemy["account_db_id"]},
    )
    up_p = next(p for p in doc_forged["players"] if p["nickname"] == uploader["name"])
    assert "earned_xp" not in up_p
    assert "earned_credits" not in up_p


@pytest.mark.asyncio
async def test_constants_store_rejects_invalid_oversized_redirect_and_caps_failed_cache(tmp_path: Path) -> None:
    # 1) Invalid *_INDICES values (negative, >= 4096, bool, non-int, non-dict) and invalid COMMON_RESULTS
    bad_cases: list[dict[str, Any]] = [
        {**_constants(), "CLIENT_PUBLIC_RESULTS_INDICES": {**_constants()["CLIENT_PUBLIC_RESULTS_INDICES"], "damage": -1}},
        {**_constants(), "CLIENT_PUBLIC_RESULTS_INDICES": {**_constants()["CLIENT_PUBLIC_RESULTS_INDICES"], "damage": 4096}},
        {**_constants(), "CLIENT_PUBLIC_RESULTS_INDICES": {**_constants()["CLIENT_PUBLIC_RESULTS_INDICES"], "damage": True}},
        {**_constants(), "INIT_ECONOMICS_INDICES": {"credits": "0"}},
        {**_constants(), "INIT_ECONOMICS_INDICES": [0, 1, 2]},
        {**_constants(), "COMMON_RESULTS": ["ok", 123]},
        {**_constants(), "COMMON_RESULTS": {"not": "a list"}},
    ]
    for i, bad_payload in enumerate(bad_cases):
        cache_dir = tmp_path / f"bad_{i}"
        store = ReplayConstantsStore(cache_dir, base_url="https://constants.test")
        target_build = BUILD + 10 + i
        with respx.mock:
            respx.get(f"https://constants.test/data/versions/{target_build}.json").mock(
                return_value=httpx.Response(200, json=bad_payload)
            )
            respx.get("https://constants.test/manifest.json").mock(return_value=httpx.Response(404))
            _, used = await store.get(target_build)
        assert used == BUILD
        assert not (cache_dir / f"{target_build}.json").exists()

    # 2) Oversized response (> 2 MiB) is rejected and not cached (even without Content-Length)
    big_dir = tmp_path / "oversized"
    big_store = ReplayConstantsStore(big_dir, base_url="https://constants.test")
    big_build = BUILD + 200
    oversized_body = b'{"pad":"' + (b"a" * (MAX_CONSTANTS_BYTES + 1024)) + b'"}'

    async def _stream_big():
        chunk = 256 * 1024
        for off in range(0, len(oversized_body), chunk):
            yield oversized_body[off : off + chunk]

    with respx.mock:
        respx.get(f"https://constants.test/data/versions/{big_build}.json").mock(
            return_value=httpx.Response(200, stream=_stream_big())
        )
        respx.get("https://constants.test/manifest.json").mock(return_value=httpx.Response(404))
        _, used = await big_store.get(big_build)
    assert used == BUILD
    assert not (big_dir / f"{big_build}.json").exists()

    # 3) Redirects are NOT followed (follow_redirects=False)
    redir_dir = tmp_path / "redir"
    redir_store = ReplayConstantsStore(redir_dir, base_url="https://constants.test")
    redir_build = BUILD + 300
    with respx.mock:
        respx.get(f"https://constants.test/data/versions/{redir_build}.json").mock(
            return_value=httpx.Response(302, headers={"Location": "https://evil.test/payload.json"})
        )
        evil_route = respx.get("https://evil.test/payload.json").mock(
            return_value=httpx.Response(200, json=_constants())
        )
        respx.get("https://constants.test/manifest.json").mock(return_value=httpx.Response(404))
        _, used = await redir_store.get(redir_build)
        assert not evil_route.called
    assert used == BUILD
    assert not (redir_dir / f"{redir_build}.json").exists()

    # 4) _failed_at is capped at MAX_FAILED_CACHE_ENTRIES (256), evicting oldest entries
    cap_store = ReplayConstantsStore(tmp_path / "cap", base_url="https://constants.test")
    for idx in range(MAX_FAILED_CACHE_ENTRIES + 20):
        cap_store._record_failure(f"data/versions/{BUILD + idx}.json")
    assert len(cap_store._failed_at) == MAX_FAILED_CACHE_ENTRIES
    assert f"data/versions/{BUILD}.json" not in cap_store._failed_at
    assert f"data/versions/{BUILD + MAX_FAILED_CACHE_ENTRIES + 19}.json" in cap_store._failed_at


# --- Normalization v2: Domination objectives, richer public signals, battle context -------------


def _row_key(raw: dict[str, Any], account_db_id: int) -> str:
    idx = _constants()["CLIENT_PUBLIC_RESULTS_INDICES"]
    return next(k for k, v in raw["playersPublicInfo"].items() if v[idx["account_db_id"]] == account_db_id)


def test_v2_normalization_extracts_domination_objectives_and_signals() -> None:
    out = normalize_results(_raw(), _constants())
    assert out["normalization_version"] == NORMALIZATION_VERSION == 6
    by_id = {p["account_db_id"]: p for p in out["players"]}

    me = by_id[out["uploader_account_db_id"]]
    # Legacy capture fields stay 0 in Domination; the cp_* fields carry the real numbers.
    assert me["capture_points"] == 0 and me["dropped_capture_points"] == 0
    assert me["cp_capture_points"] == 60.0 and me["cp_dropped_points"] == 0.0
    assert me["raw_xp"] == 1226 and me["xp"] == 1839
    assert (me["tpds_spotted"], me["first_ships_spotted_by_ship"], me["first_ships_spotted_by_plane"]) == (18, 4, 0)
    assert me["remained_hp"] == 0 and me["max_health"] == 23650
    assert me["prebattle_id"] == 1 and me["killer_db_id"] == 1003 and me["team_damage"] == 0
    assert by_id[1008]["remained_hp"] == 42700 and by_id[1008]["survived"] is True
    assert by_id[1021]["cp_capture_points"] == 117.0
    assert by_id[1020]["cp_dropped_points"] == 43.0

    # Per-player cp points add up to the per-team totals (which are deduplicated, not summed).
    team_obj = out["battle_context"]["team_objectives"]
    assert team_obj == {"0": {"captured": 120.0, "dropped": 75.0}, "1": {"captured": 240.0, "dropped": 0.0}}
    for team, obj in team_obj.items():
        rows = [p for p in out["players"] if str(p["team_id"]) == team]
        assert sum(p["cp_capture_points"] for p in rows) == obj["captured"]
        assert sum(p["cp_dropped_points"] for p in rows) == obj["dropped"]

    # Potential includes air-strike / depth-charge aggro on top of artillery + torpedo aggro.
    assert by_id[1000]["potential"] == int(round(1033100.0 + 45600.0 + 654500.0))
    assert by_id[1002]["potential"] == int(round(1556100.0 + 1301287.2360000003))

    assert out["battle_context"] == {
        "scenario_name": "domination_4point",
        "game_mode": 7,
        "team_build_type_id": 0,
        "map_type_id": 20,
        "pve_operation_id": 0,
        "event_operation_id": 0,
        "win_type_id": 13,
        "finish_reason": "TIMEOUT",
        "team_objectives": team_obj,
    }


def test_raw_xp_is_pre_win_multiplier_scoreboard_xp() -> None:
    out = normalize_results(_raw(), _constants())
    for p in out["players"]:
        assert p["raw_xp"] is not None and p["raw_xp"] > 0
        if p["team_id"] == out["winner_team_id"]:
            assert abs(p["xp"] - p["raw_xp"] * 1.5) <= 2, p  # win bonus x1.5
        else:
            assert p["xp"] == p["raw_xp"], p  # loss x1.0


def test_v2_fields_absent_from_constants_are_none_not_zero() -> None:
    const = _constants()
    idx = const["CLIENT_PUBLIC_RESULTS_INDICES"]
    for k in (
        "cp_capture_points",
        "cp_dropped_points",
        "tpds_spotted",
        "remained_hp",
        "first_ships_spotted_by_ship",
        "killer_db_id",
        "team_damage",
        "dropped_capture_points",
        "agro_air",
        "agro_dbomb",
        "team_captured_points",
        "team_dropped_points",
    ):
        idx.pop(k)
    out = normalize_results(_raw(), const)
    p = next(p for p in out["players"] if p["account_db_id"] == 1000)
    assert p["cp_capture_points"] is None and p["cp_dropped_points"] is None
    assert p["tpds_spotted"] is None and p["remained_hp"] is None
    assert p["first_ships_spotted_by_ship"] is None and p["killer_db_id"] is None
    assert p["team_damage"] == 0 and p["dropped_capture_points"] == 0
    assert p["potential"] == int(round(1033100.0 + 45600.0))
    assert out["battle_context"]["team_objectives"] == {}


def test_scenario_name_is_capped() -> None:
    raw = _raw()
    names = _constants()["COMMON_RESULTS"]
    raw["commonList"][names.index("scenario_name")] = "x" * 1000
    out = normalize_results(raw, _constants())
    assert out["battle_context"]["scenario_name"] == "x" * 128


@pytest.mark.parametrize(
    ("field", "value", "error"),
    [
        ("raw_exp", 5000, "value_out_of_bounds:raw_exp"),  # forged raw_xp far above scoreboard xp
        ("remained_hp", 999_999, "value_out_of_bounds"),
        ("tpds_spotted", 1025, "value_out_of_bounds:tpds_spotted"),
        ("first_ships_spotted_by_ship", 65, "value_out_of_bounds:first_ships_spotted_by_ship"),
        ("first_ships_spotted_by_plane", -1, "value_out_of_bounds:first_ships_spotted_by_plane"),
        ("cp_capture_points", 10_001.0, "value_out_of_bounds:cp_capture_points"),
        ("cp_dropped_points", -5.0, "negative_value:cp_dropped_points"),
        ("cp_capture_points", float("nan"), "non_finite_number:cp_capture_points"),
        ("team_damage", 2_000_001, "value_out_of_bounds:team_damage"),
        ("team_damage", -1, "value_out_of_bounds:team_damage"),
    ],
)
def test_v2_bounds_reject_forged_values(field: str, value: Any, error: str) -> None:
    raw = _raw()
    idx = _constants()["CLIENT_PUBLIC_RESULTS_INDICES"]
    raw["playersPublicInfo"][_row_key(raw, 1015)][idx[field]] = value
    with pytest.raises(ReplayResultsError, match=error):
        normalize_results(raw, _constants())


def test_remained_hp_buffed_overkill_and_strict_bounds() -> None:
    idx = _constants()["CLIENT_PUBLIC_RESULTS_INDICES"]

    # 1. Above max_health (e.g. Arms Race HP buffs) is accepted and suppresses healed_hp_min
    raw_buff = _raw()
    row_buff = raw_buff["playersPublicInfo"][_row_key(raw_buff, 1008)]
    buffed_hp = int(row_buff[idx["max_health"]]) + 15_000
    row_buff[idx["remained_hp"]] = buffed_hp
    out_buff = normalize_results(raw_buff, _constants())
    p_buff = next(p for p in out_buff["players"] if p["account_db_id"] == 1008)
    assert p_buff["remained_hp"] == buffed_hp
    assert p_buff["healed_hp_min"] is None

    # Exact MAX_PLAYER_HEALTH boundary is accepted (healed_hp_min suppressed since > max_health)
    raw_max = _raw()
    raw_max["playersPublicInfo"][_row_key(raw_max, 1008)][idx["remained_hp"]] = MAX_PLAYER_HEALTH
    out_max = normalize_results(raw_max, _constants())
    p_max = next(p for p in out_max["players"] if p["account_db_id"] == 1008)
    assert p_max["remained_hp"] == MAX_PLAYER_HEALTH
    assert p_max["healed_hp_min"] is None

    # Fractional HP slightly above max_health (rounds down to max_health) still suppresses healed_hp_min
    raw_frac = _raw()
    row_frac = raw_frac["playersPublicInfo"][_row_key(raw_frac, 1008)]
    max_hp_val = int(row_frac[idx["max_health"]])
    row_frac[idx["remained_hp"]] = max_hp_val + 0.25
    out_frac = normalize_results(raw_frac, _constants())
    p_frac = next(p for p in out_frac["players"] if p["account_db_id"] == 1008)
    assert p_frac["remained_hp"] == max_hp_val
    assert p_frac["healed_hp_min"] is None

    # 2. Negative overkill remained_hp is clamped to 0 and suppresses healed_hp_min
    for neg_val in (-1, -1500, -0.4, -MAX_PLAYER_HEALTH):
        raw_neg = _raw()
        raw_neg["playersPublicInfo"][_row_key(raw_neg, 1008)][idx["remained_hp"]] = neg_val
        out_neg = normalize_results(raw_neg, _constants())
        p_neg = next(p for p in out_neg["players"] if p["account_db_id"] == 1008)
        assert p_neg["remained_hp"] == 0
        assert p_neg["healed_hp_min"] is None

    # 3. Published null normalizes to 0 and preserves ordinary healing estimate
    raw_null = _raw()
    raw_null["playersPublicInfo"][_row_key(raw_null, 1008)][idx["remained_hp"]] = None
    out_null = normalize_results(raw_null, _constants())
    p_null = next(p for p in out_null["players"] if p["account_db_id"] == 1008)
    assert p_null["remained_hp"] == 0
    assert p_null["healed_hp_min"] is not None

    # 4. Strict pre-rounding bounds & type checks reject out-of-range / malformed values
    for bad_val, err in (
        (MAX_PLAYER_HEALTH + 0.4, "value_out_of_bounds:remained_hp"),
        (-MAX_PLAYER_HEALTH - 0.4, "value_out_of_bounds:remained_hp"),
        (MAX_PLAYER_HEALTH + 1, "value_out_of_bounds:remained_hp"),
        (-MAX_PLAYER_HEALTH - 1, "value_out_of_bounds:remained_hp"),
        (True, "invalid_number:remained_hp"),
        ("100", "invalid_number:remained_hp"),
        (float("nan"), "non_finite_number:remained_hp"),
        (float("inf"), "non_finite_number:remained_hp"),
        (float("-inf"), "non_finite_number:remained_hp"),
    ):
        raw_bad = _raw()
        raw_bad["playersPublicInfo"][_row_key(raw_bad, 1008)][idx["remained_hp"]] = bad_val
        with pytest.raises(ReplayResultsError, match=err):
            normalize_results(raw_bad, _constants())

    # 5. Fingerprint & merge semantics: clamped negative matches genuine 0, preserves healed_hp_min=None in both orders
    raw_zero = _raw()
    raw_zero["playersPublicInfo"][_row_key(raw_zero, 1008)][idx["remained_hp"]] = 0
    raw_neg_match = _raw()
    raw_neg_match["accountDBID"] = 1021
    raw_neg_match["playersPublicInfo"][_row_key(raw_neg_match, 1008)][idx["remained_hp"]] = -250
    norm_zero = normalize_results(raw_zero, _constants())
    norm_neg = normalize_results(raw_neg_match, _constants())
    assert next(p for p in norm_zero["players"] if p["account_db_id"] == 1008)["healed_hp_min"] is not None
    assert next(p for p in norm_neg["players"] if p["account_db_id"] == 1008)["healed_hp_min"] is None

    merged_ok = merge_results(norm_zero, norm_neg)
    assert merged_ok["uploader_account_db_ids"] == [1015, 1021]
    assert next(p for p in merged_ok["players"] if p["account_db_id"] == 1008)["healed_hp_min"] is None

    merged_rev = merge_results(norm_neg, norm_zero)
    assert merged_rev["uploader_account_db_ids"] == [1015, 1021]
    assert next(p for p in merged_rev["players"] if p["account_db_id"] == 1008)["healed_hp_min"] is None

    # Same-version v5 merge still backfills other v5 fields (e.g. killer_weapon, received_module_crits)
    sparse_v5 = copy.deepcopy(norm_neg)
    rich_v5 = copy.deepcopy(norm_zero)
    p_sparse = next(p for p in sparse_v5["players"] if p["account_db_id"] == 1008)
    p_rich = next(p for p in rich_v5["players"] if p["account_db_id"] == 1008)
    p_sparse["killer_weapon"] = None
    p_sparse["received_module_crits"] = {}
    p_rich["killer_weapon"] = "AP_SHELL"
    p_rich["received_module_crits"] = {"crits_engine": 2}
    merged_v5 = merge_results(sparse_v5, rich_v5)
    p_merged = next(p for p in merged_v5["players"] if p["account_db_id"] == 1008)
    assert p_merged["killer_weapon"] == "AP_SHELL"
    assert p_merged["received_module_crits"] == {"crits_engine": 2}
    assert p_merged["healed_hp_min"] is None

    raw_diff_hp = _raw()
    raw_diff_hp["accountDBID"] = 1021
    raw_diff_hp["playersPublicInfo"][_row_key(raw_diff_hp, 1008)][idx["remained_hp"]] = buffed_hp
    with pytest.raises(ReplayConflictError, match="replay_public_results_conflict"):
        merge_results(
            normalize_results(raw_zero, _constants()),
            normalize_results(raw_diff_hp, _constants()),
        )

    # Within rounding slack raw_xp may sit marginally above xp; exactly equal is always fine.
    ok = _raw()
    ok_row = ok["playersPublicInfo"][_row_key(ok, 1000)]
    ok_row[idx["raw_exp"]] = ok_row[idx["exp"]] + 2
    normalize_results(ok, _constants())


def test_private_earnings_computes_net_credits_and_total_ship_xp() -> None:
    const = _constants()
    pidx = const["PLAYER_PRIVATE_RESULTS_INDICES"]
    iidx = const["INIT_ECONOMICS_INDICES"]
    cidx = const["COMMON_ECONOMICS_INDICES"]
    sidx = const["SUBTOTAL_ECONOMICS_INDICES"]

    def _build_raw(premium_type: int, base_credits: int = 308_582, repair: int = 54_000, ammo: int = 50_955) -> dict[str, Any]:
        raw = _raw()
        pdl: list[Any] = [None] * (max(pidx.values()) + 1)
        pdl[pidx["premium_type"]] = premium_type

        init = [0] * (max(iidx.values()) + 1)
        init[iidx["credits"]] = base_credits
        init[iidx["exp"]] = 1_876
        pdl[pidx["init_economics"]] = init

        com: list[Any] = [0] * (max(cidx.values()) + 1)
        com[cidx["credits_enabled"]] = True
        com[cidx["exp_enabled"]] = True
        com[cidx["ship_service_enabled"]] = True
        com[cidx["wows_premium_credits_factor"]] = 1.5
        com[cidx["premium_credits_factor"]] = 1.5
        com[cidx["wows_premium_exp_factor"]] = 1.65
        com[cidx["premium_exp_factor"]] = 1.5
        com[cidx["auto_repair_credits"]] = repair
        com[cidx["auto_repair_factor"]] = 0.9
        com[cidx["auto_load_credits"]] = ammo
        pdl[pidx["common_economics"]] = com

        sub: list[Any] = [{"base": [], "mod": [], "sse": []} for _ in range(max(sidx.values()) + 1)]
        sub[sidx["credits"]] = {
            "base": [["ECON_PACK", 0.1, True, 0]],
            "mod": [["BOOSTER_320", 3.2, True, 0], ["UNAPPLIED", 1.0, False, 0]],
            "sse": [],
        }
        sub[sidx["ship_exp"]] = {
            "base": [["FIRST_WIN", 0.5, True, 0], ["CLAN_SUPPLY_BONUS", 0.03, True, 0]],
            "mod": [["XP_BOOST", 2.0, True, 0]],
            "sse": [],
        }
        pdl[pidx["subtotal_economics"]] = sub
        raw["privateDataList"] = pdl
        return raw

    # WoWS Premium (type 2): 308,582 * 1.5 = 462,873; +320% (1,481,194) +10% (46,288) - 104,955 = 1,885,400
    out_prem = normalize_results(_build_raw(premium_type=2), const)
    priv_prem = out_prem["private"][str(out_prem["uploader_account_db_id"])]
    assert priv_prem["credits"] == 1_885_400
    # Ship XP: round(1876 * 1.65) = 3095; +50% (1548) +3% (93) +200% (6190) = 10,926
    assert priv_prem["xp"] == 10_926

    # Standard account (type 0): 308,582 + 987,463 + 30,859 - 104,955 = 1,221,949
    out_std = normalize_results(_build_raw(premium_type=0), const)
    priv_std = out_std["private"][str(out_std["uploader_account_db_id"])]
    assert priv_std["credits"] == 1_221_949

    # Net negative credits (high service costs with low earnings) are preserved without error
    out_neg = normalize_results(_build_raw(premium_type=0, base_credits=10_000, repair=135_000, ammo=25_000), const)
    priv_neg = out_neg["private"][str(out_neg["uploader_account_db_id"])]
    assert priv_neg["credits"] < 0


def _as_v1(results: dict[str, Any]) -> dict[str, Any]:
    """What the v1 normalizer stored for the same battle."""
    v1 = copy.deepcopy(results)
    v1.pop("normalization_version")
    v1.pop("battle_context")
    raw = _raw()
    idx = _constants()["CLIENT_PUBLIC_RESULTS_INDICES"]
    for p in v1["players"]:
        for f in V2_PLAYER_BACKFILL_FIELDS:
            p.pop(f)
        row = raw["playersPublicInfo"][_row_key(raw, p["account_db_id"])]
        p["potential"] = int(round(row[idx["agro_art"]] + row[idx["agro_tpd"]]))
    return v1


def test_merge_backfills_v2_fields_into_v1_store() -> None:
    v2 = normalize_results(_raw(), _constants())
    existing = merge_results(None, _as_v1(v2))
    existing["players"][0]["earned_marker"] = "keep-me"

    raw_b = _raw()
    raw_b["accountDBID"] = 1021
    incoming = normalize_results(raw_b, _constants())
    merged = merge_results(existing, incoming)

    assert merged["normalization_version"] == NORMALIZATION_VERSION
    assert merged["battle_context"] == v2["battle_context"]
    assert merged["uploader_account_db_ids"] == [1015, 1021]
    assert set(merged["private"]) == {"1015", "1021"}
    assert merged["uploader_account_db_id"] == 1015  # original uploader kept
    by_id = {p["account_db_id"]: p for p in merged["players"]}
    want = {p["account_db_id"]: p for p in v2["players"]}
    for acc, p in by_id.items():
        for f in V2_PLAYER_BACKFILL_FIELDS:
            assert p[f] == want[acc][f]
        assert p["potential"] == want[acc]["potential"]
        assert p["damage"] == want[acc]["damage"] and p["raw_xp"] == want[acc]["raw_xp"]
    assert merged["players"][0]["earned_marker"] == "keep-me"
    assert existing["players"][0].get("cp_capture_points", "absent") == "absent"  # input not mutated


def test_merge_upgrades_v2_asw_double_count_to_v3_without_conflict() -> None:
    """A battle with 1-4 ASW players accepted under v2 (double-counted under aircraft) must merge
    cleanly with a v3 upload without raising ReplayConflictError, while v3-vs-v3 tampering still conflicts.
    """
    raw = _raw()
    consts = _constants()
    idx = consts["CLIENT_PUBLIC_RESULTS_INDICES"]
    rows = list(raw["playersPublicInfo"].values())
    for i in range(2):  # 2/24 < 20% -> previously accepted under v2
        rows[i][idx["damage_adbomb"]] = 4165
        rows[i][idx["damage_dbomb_airsupport"]] = 4165
        rows[i][idx["damage"]] = int(rows[i][idx["damage"]]) + 4165
    rows[2][idx["received_damage_adbomb"]] = 4165
    rows[2][idx["received_damage_dbomb_airsupport"]] = 4165

    v3_a = normalize_results(raw, consts)
    # Simulate what v2 previously persisted: normalization_version=2, ASW double-counted under aircraft/received
    v2_stored = copy.deepcopy(v3_a)
    v2_stored["normalization_version"] = 2
    v2_stored["damage_mismatches"] = 2
    for i in range(2):
        bd = dict(v2_stored["players"][i]["damage_breakdown"])
        dc = bd.get("depth_charge", 0) - 4165
        if dc > 0:
            bd["depth_charge"] = dc
        else:
            bd.pop("depth_charge", None)
        bd["aircraft"] = bd.get("aircraft", 0) + 8330
        v2_stored["players"][i]["damage_breakdown"] = bd
    v2_stored["players"][2]["damage_received"] += 4165
    existing = merge_results(None, v2_stored)

    raw_b = copy.deepcopy(raw)
    raw_b["accountDBID"] = 1021
    v3_b = normalize_results(raw_b, consts)

    merged = merge_results(existing, v3_b)
    assert merged["normalization_version"] == NORMALIZATION_VERSION
    assert merged["damage_mismatches"] == 0
    assert merged["uploader_account_db_ids"] == [1015, 1021]
    assert set(merged["private"]) == {"1015", "1021"}
    for i in range(2):
        assert merged["players"][i]["damage_breakdown"] == v3_b["players"][i]["damage_breakdown"]
    assert merged["players"][2]["damage_received"] == v3_b["players"][2]["damage_received"]

    # Same-version v3 re-upload with tampered damage_breakdown or damage_received must still conflict
    tampered_bd = copy.deepcopy(v3_b)
    tampered_bd["players"][0]["damage_breakdown"]["aircraft"] = 99999
    with pytest.raises(ReplayConflictError, match="replay_public_results_conflict"):
        merge_results(merged, tampered_bd)

    tampered_recv = copy.deepcopy(v3_b)
    tampered_recv["players"][2]["damage_received"] += 100
    with pytest.raises(ReplayConflictError, match="replay_public_results_conflict"):
        merge_results(merged, tampered_recv)


def test_merge_rejects_conflicting_public_facts() -> None:
    v2 = normalize_results(_raw(), _constants())
    v1 = merge_results(None, _as_v1(v2))

    forged = copy.deepcopy(v2)
    forged["uploader_account_db_id"] = 1021
    forged["players"][3]["damage"] += 1000
    with pytest.raises(ReplayConflictError, match="replay_public_results_conflict"):
        merge_results(v1, forged)

    other_winner = copy.deepcopy(v2)
    other_winner["winner_team_id"] = 0
    with pytest.raises(ReplayConflictError, match="replay_public_results_conflict"):
        merge_results(v1, other_winner)

    # Same-version re-upload with tampered potential also raises conflict.
    stored = merge_results(None, v2)
    again = copy.deepcopy(v2)
    again["players"][0]["potential"] = 1
    with pytest.raises(ReplayConflictError, match="replay_public_results_conflict"):
        merge_results(stored, again)


def test_late_replay_attachment_upgrades_completed_wg_summary_and_is_idempotent(tmp_path: Path) -> None:
    client, container, dbm = _build_api(tmp_path)
    try:
        raw = _raw()
        raw["arenaUniqueID"] = 9_007_199_254_740_993  # > Number.MAX_SAFE_INTEGER (2^53)
        rows = normalize_results(raw, _constants())["players"]
        uploader = next(r for r in rows if r["account_db_id"] == raw["accountDBID"])
        hidden_name = next(r["name"] for r in rows if r["team_id"] != uploader["team_id"])

        acc = container.accounts.create_email_account(
            email="late@example.com",
            password_hash="h",
            display_name="Late",
            is_approved=True,
            email_verified=True,
        )
        container.repo.bind_account(
            discord_user_id=acc.binding_owner_id,
            realm="na",
            account_id=uploader["account_db_id"],
            nickname=uploader["name"],
        )
        token = container.auth.issue_access_token(acc)

        # Build an already-completed WG-only match with diluted, hidden, and unresolved players
        doc = _match_doc(acc.id, "m_late", uploader, rows, hidden_name, status="completed")
        doc["ended_at"] = doc["started_at"] + 900
        doc["outcome"] = "win"
        for idx, p in enumerate(doc["players"]):
            if p["nickname"] == hidden_name:
                p["post_status"] = "hidden"
            elif idx == 1:
                p["post_status"] = "diluted"
                p["actual_battles_delta"] = 3
            elif idx == 2:
                p["post_status"] = "unresolved"
            else:
                p["post_status"] = "exact"
                p["actual_damage"] = 12345
                p["actual_rating"] = 5.2
        container.accounts.save_live_match(doc)

        headers = {"Authorization": f"Bearer {token}"}
        payload = {
            "client_version": CLIENT_VERSION,
            "results_json": json.dumps(raw),
            "arena_unique_id": str(raw["arenaUniqueID"]),
            "source": "auto_scan",
            "replay_header": {
                "map_name": doc["map_name"],
                "match_group": doc["match_group"],
                "started_at": doc["started_at"] + 12,
            },
        }
        r1 = client.post("/api/v1/radar/matches/m_late/replay-results", json=payload, headers=headers)
        assert r1.status_code == 200, r1.text
        body1 = r1.json()
        assert body1["attachment"]["state"] == "applied"
        assert body1["attachment"]["arena_unique_id"] == "9007199254740993"
        assert body1["attachment"]["replay_player_count"] == 24
        cov1 = body1["match"]["coverage"]
        assert cov1["result_source"] == "replay"
        assert cov1["replay_source"] == "auto_scan"
        assert cov1["exact_count"] == 24
        assert cov1["hidden_count"] == 0  # Disjoint: hidden player resolved by replay is NOT double-counted
        assert cov1["diluted_count"] == 0
        assert cov1["unresolved_count"] == 0
        assert body1["match"]["ended_at"] == doc["ended_at"]  # Original ended_at preserved

        # Second identical upload is an idempotent no-op ("already_applied")
        r2 = client.post("/api/v1/radar/matches/m_late/replay-results", json=payload, headers=headers)
        assert r2.status_code == 200, r2.text
        assert r2.json()["attachment"]["state"] == "already_applied"

        # Different arenaUniqueID on the same already-attached match -> 409 Conflict
        raw_conflict = copy.deepcopy(raw)
        raw_conflict["arenaUniqueID"] = 9_007_199_254_740_999
        r_conflict = client.post(
            "/api/v1/radar/matches/m_late/replay-results",
            json={
                "client_version": CLIENT_VERSION,
                "results_json": json.dumps(raw_conflict),
                "arena_unique_id": str(raw_conflict["arenaUniqueID"]),
                "source": "manual",
            },
            headers=headers,
        )
        assert r_conflict.status_code == 409
        assert r_conflict.json()["detail"] == "replay_arena_conflict"

        # Map mismatch in replay_header -> 422
        r_map = client.post(
            "/api/v1/radar/matches/m_late/replay-results",
            json={
                **payload,
                "replay_header": {
                    "map_name": "spaces/99_wrong_map",
                    "match_group": doc["match_group"],
                    "started_at": doc["started_at"],
                },
            },
            headers=headers,
        )
        assert r_map.status_code == 422
        assert r_map.json()["detail"] == "replay_results_rejected:map_mismatch"
    finally:
        dbm.close()


def test_reupload_same_replay_regenerates_stale_private_earnings(tmp_path: Path) -> None:
    """Explicit re-parse: re-POSTing the same replay recomputes stale (pre-fix) net credits / total XP."""
    client, container, dbm = _build_api(tmp_path)
    try:
        raw = _raw()
        raw["arenaUniqueID"] = 777001
        rows = normalize_results(raw, _constants())["players"]
        uploader = next(r for r in rows if r["account_db_id"] == raw["accountDBID"])
        hidden_name = next(r["name"] for r in rows if r["team_id"] != uploader["team_id"])
        acc = container.accounts.create_email_account(
            email="regen@example.com",
            password_hash="h",
            display_name="Regen",
            is_approved=True,
            email_verified=True,
        )
        container.repo.bind_account(
            discord_user_id=acc.binding_owner_id,
            realm="na",
            account_id=uploader["account_db_id"],
            nickname=uploader["name"],
        )
        token = container.auth.issue_access_token(acc)
        doc = _match_doc(acc.id, "m_regen", uploader, rows, hidden_name, status="completed")
        container.accounts.save_live_match(doc)
        headers = {"Authorization": f"Bearer {token}"}
        payload = {
            "client_version": CLIENT_VERSION,
            "results_json": json.dumps(raw),
            "arena_unique_id": str(raw["arenaUniqueID"]),
            "source": "manual",
        }
        r1 = client.post("/api/v1/radar/matches/m_regen/replay-results", json=payload, headers=headers)
        assert r1.status_code == 200, r1.text
        self1 = next(p for p in r1.json()["match"]["players"] if p.get("is_self"))
        fresh_credits, fresh_xp = self1["earned_credits"], self1["earned_xp"]
        assert fresh_credits is not None and fresh_xp is not None

        # Simulate values stored by an older (pre-fix) server: stale shared cache + stale owner match.
        stale_credits, stale_xp = 123, 45
        rkey = match_roster_key(container.accounts.get_live_match_for_owner("m_regen", acc.id))
        stored = container.accounts.get_replay_results(rkey, arena_unique_id=777001)
        upl_key = str(uploader["account_db_id"])
        assert stored and upl_key in stored.get("private", {})
        stored["private"][upl_key] = {"credits": stale_credits, "xp": stale_xp}
        container.accounts.save_replay_results(
            rkey,
            realm="na",
            arena_unique_id=777001,
            game_build=0,
            constants_build=0,
            results=stored,
            match_started_at=doc["started_at"],
        )
        live = container.accounts.get_live_match_for_owner("m_regen", acc.id)
        for p in live["players"]:
            if p.get("is_self"):
                p["earned_credits"], p["earned_xp"] = stale_credits, stale_xp
        container.accounts.save_live_match(live)
        seeded = container.accounts.get_replay_results(rkey, arena_unique_id=777001)["private"][upl_key]
        assert (seeded["credits"], seeded["xp"]) == (stale_credits, stale_xp)

        r2 = client.post("/api/v1/radar/matches/m_regen/replay-results", json=payload, headers=headers)
        assert r2.status_code == 200, r2.text
        assert r2.json()["attachment"]["state"] == "applied"
        self2 = next(p for p in r2.json()["match"]["players"] if p.get("is_self"))
        assert (self2["earned_credits"], self2["earned_xp"]) == (fresh_credits, fresh_xp)
        persisted = next(
            p for p in container.accounts.get_live_match_for_owner("m_regen", acc.id)["players"] if p.get("is_self")
        )
        assert (persisted["earned_credits"], persisted["earned_xp"]) == (fresh_credits, fresh_xp)
        cache = container.accounts.get_replay_results(rkey, arena_unique_id=777001)
        upl_cache = cache["private"][upl_key]
        assert (upl_cache["credits"], upl_cache["xp"]) == (fresh_credits, fresh_xp)

        r3 = client.post("/api/v1/radar/matches/m_regen/replay-results", json=payload, headers=headers)
        assert r3.status_code == 200, r3.text
        assert r3.json()["attachment"]["state"] == "already_applied"

        # History rail exposes the self rating (exact/diluted only), gated together with its color.
        listing = client.get("/api/v1/radar/matches", headers=headers).json()["matches"]
        item = next(m for m in listing if m["id"] == "m_regen")
        assert isinstance(item["self_actual_rating"], float)
        assert item["self_actual_color"] == persisted.get("actual_color")
    finally:
        dbm.close()


def test_list_matches_self_rating_null_unless_displayable(tmp_path: Path) -> None:
    client, container, dbm = _build_api(tmp_path)
    try:
        raw = _raw()
        rows = normalize_results(raw, _constants())["players"]
        uploader = next(r for r in rows if r["account_db_id"] == raw["accountDBID"])
        hidden_name = next(r["name"] for r in rows if r["team_id"] != uploader["team_id"])
        acc = container.accounts.create_email_account(
            email="rate@example.com",
            password_hash="h",
            display_name="Rate",
            is_approved=True,
            email_verified=True,
        )
        token = container.auth.issue_access_token(acc)
        headers = {"Authorization": f"Bearer {token}"}
        cases = (
            ("m_zero", "exact", 0.0),
            ("m_dil", "diluted", 6.4),
            ("m_unres", "unresolved", 6.0),
            ("m_bool", "exact", True),
            ("m_nan", "exact", float("nan")),
            ("m_inf", "exact", float("inf")),
            ("m_huge", "exact", 10**400),
        )
        for mid, status, rating in cases:
            d = _match_doc(acc.id, mid, uploader, rows, hidden_name, status="completed")
            for p in d["players"]:
                if p.get("is_self"):
                    p["post_status"], p["actual_rating"], p["actual_color"] = status, rating, "#abc"
            container.accounts.save_live_match(d)
        listing = {m["id"]: m for m in client.get("/api/v1/radar/matches", headers=headers).json()["matches"]}
        assert listing["m_zero"]["self_actual_rating"] == 0.0
        assert listing["m_zero"]["self_actual_color"] == "#abc"
        assert listing["m_dil"]["self_actual_rating"] == 6.4
        for mid in ("m_unres", "m_bool", "m_nan", "m_inf", "m_huge"):
            assert listing[mid]["self_actual_rating"] is None, mid
            assert listing[mid]["self_actual_color"] is None, mid
    finally:
        dbm.close()


def test_late_replay_rejects_public_conflict_and_ambiguous_rematch(tmp_path: Path) -> None:
    client, container, dbm = _build_api(tmp_path)
    try:
        raw = _raw()
        raw["arenaUniqueID"] = 555001
        rows = normalize_results(raw, _constants())["players"]
        uploader = next(r for r in rows if r["account_db_id"] == raw["accountDBID"])
        mate = next(r for r in rows if r["team_id"] == uploader["team_id"] and r is not uploader)

        acc_a = container.accounts.create_email_account(
            email="pa@example.com", password_hash="h", display_name="PA", is_approved=True, email_verified=True
        )
        acc_b = container.accounts.create_email_account(
            email="pb@example.com", password_hash="h", display_name="PB", is_approved=True, email_verified=True
        )
        container.repo.bind_account(
            discord_user_id=acc_a.binding_owner_id, realm="na", account_id=uploader["account_db_id"], nickname=uploader["name"]
        )
        container.repo.bind_account(
            discord_user_id=acc_b.binding_owner_id, realm="na", account_id=mate["account_db_id"], nickname=mate["name"]
        )
        tok_a = container.auth.issue_access_token(acc_a)
        tok_b = container.auth.issue_access_token(acc_b)

        now = int(time.time())
        doc_a = _match_doc(acc_a.id, "m_pa", uploader, rows, "", started_at=now - 600, status="completed")
        doc_b = _match_doc(acc_b.id, "m_pb", mate, rows, "", started_at=now - 600, status="completed")
        container.accounts.save_live_match(doc_a)
        container.accounts.save_live_match(doc_b)

        r1 = client.post(
            "/api/v1/radar/matches/m_pa/replay-results",
            json={"client_version": CLIENT_VERSION, "results": raw, "source": "watcher"},
            headers={"Authorization": f"Bearer {tok_a}"},
        )
        assert r1.status_code == 200

        # Squadmate uploads tampered public damage under the same arena_unique_id -> 409 conflict
        raw_tampered = copy.deepcopy(raw)
        raw_tampered["accountDBID"] = mate["account_db_id"]
        dmg_idx = _constants()["CLIENT_PUBLIC_RESULTS_INDICES"]["damage"]
        he_idx = _constants()["CLIENT_PUBLIC_RESULTS_INDICES"]["damage_main_he"]
        first_key = next(iter(raw_tampered["playersPublicInfo"]))
        raw_tampered["playersPublicInfo"][first_key][dmg_idx] += 500
        raw_tampered["playersPublicInfo"][first_key][he_idx] += 500
        r2 = client.post(
            "/api/v1/radar/matches/m_pb/replay-results",
            json={"client_version": CLIENT_VERSION, "results": raw_tampered, "source": "manual"},
            headers={"Authorization": f"Bearer {tok_b}"},
        )
        assert r2.status_code == 409
        assert r2.json()["detail"] == "replay_public_results_conflict"

        # Two unattached same-roster rematches for the same owner with ambiguous header timestamp -> 409
        acc_c = container.accounts.create_email_account(
            email="pc@example.com", password_hash="h", display_name="PC", is_approved=True, email_verified=True
        )
        # Unverified owner uploading to two identical-roster matches 30s apart
        m_r1 = _match_doc(acc_c.id, "m_r1", uploader, rows, "", started_at=now - 500, status="completed")
        m_r2 = _match_doc(acc_c.id, "m_r2", uploader, rows, "", started_at=now - 470, status="completed")
        container.accounts.save_live_match(m_r1)
        container.accounts.save_live_match(m_r2)
        tok_c = container.auth.issue_access_token(acc_c)
        r_amb = client.post(
            "/api/v1/radar/matches/m_r1/replay-results",
            json={
                "client_version": CLIENT_VERSION,
                "results": raw,
                "source": "auto_scan",
                "replay_header": {
                    "map_name": m_r1["map_name"],
                    "match_group": m_r1["match_group"],
                    "started_at": now - 485,
                },
            },
            headers={"Authorization": f"Bearer {tok_c}"},
        )
        assert r_amb.status_code == 409
        assert r_amb.json()["detail"] == "replay_match_ambiguous"
    finally:
        dbm.close()


def test_trigger_postgame_check_skips_replay_backed_match(tmp_path: Path) -> None:
    dbm = DatabaseManager(tmp_path / "rescue.db").open()
    repo = Repository(dbm)
    accounts = AccountsRepository(dbm)
    radar = RadarService(
        repo, accounts, WGApiClient("k", rate_per_sec=500.0), EventBus(), constants_cache_dir=tmp_path / "c"
    )
    try:
        raw = _raw()
        rows = normalize_results(raw, _constants())["players"]
        uploader = next(r for r in rows if r["account_db_id"] == raw["accountDBID"])
        acc = accounts.create_email_account(
            email="r@example.com", password_hash="h", display_name="R", is_approved=True, email_verified=True
        )
        doc = _match_doc(acc.id, "m_res", uploader, rows, "", status="partial")
        doc["coverage"] = {"result_source": "replay"}
        doc["players"][0]["post_status"] = "unresolved"
        doc["players"][0]["pre_ship_snapshot"] = {"battles": 1}
        accounts.save_live_match(doc)

        assert radar.trigger_postgame_check("m_res", acc.id) is False
    finally:
        dbm.close()



def test_arena_id_serialized_as_string_and_enforces_single_owner_match_and_dual_team_privacy(
    tmp_path: Path,
) -> None:
    client, container, dbm = _build_api(tmp_path)
    try:
        raw = _raw()
        raw["arenaUniqueID"] = 9_007_199_254_740_995  # > 2^53
        rows = normalize_results(raw, _constants())["players"]
        uploader = next(r for r in rows if r["account_db_id"] == raw["accountDBID"])
        enemy = next(r for r in rows if r["team_id"] != uploader["team_id"])

        acc = container.accounts.create_email_account(
            email="single@example.com", password_hash="h", display_name="Single", is_approved=True, email_verified=True
        )
        container.repo.bind_account(
            discord_user_id=acc.binding_owner_id, realm="na", account_id=uploader["account_db_id"], nickname=uploader["name"]
        )
        tok = container.auth.issue_access_token(acc)
        now = int(time.time())
        m1 = _match_doc(acc.id, "m_one_1", uploader, rows, "", started_at=now - 800, status="completed")
        m2 = _match_doc(acc.id, "m_one_2", uploader, rows, "", started_at=now - 400, status="completed")
        container.accounts.save_live_match(m1)
        container.accounts.save_live_match(m2)

        r1 = client.post(
            "/api/v1/radar/matches/m_one_1/replay-results",
            json={"client_version": CLIENT_VERSION, "results_json": json.dumps(raw), "source": "auto_scan"},
            headers={"Authorization": f"Bearer {tok}"},
        )
        assert r1.status_code == 200
        # Client payload exposes 64-bit arena ID as decimal string (no JS Number rounding)
        assert r1.json()["match"]["coverage"]["replay_arena_unique_id"] == "9007199254740995"
        # m_one_2 belonging to the same owner must NOT have been auto-attached by sibling fan-out
        m2_after = container.accounts.get_live_match_for_owner("m_one_2", acc.id)
        assert m2_after is not None and (m2_after.get("coverage") or {}).get("result_source") != "replay"

        # Attempting to directly attach the same arena_unique_id to m_one_2 returns 409 conflict
        r2 = client.post(
            "/api/v1/radar/matches/m_one_2/replay-results",
            json={"client_version": CLIENT_VERSION, "results_json": json.dumps(raw), "source": "manual"},
            headers={"Authorization": f"Bearer {tok}"},
        )
        assert r2.status_code == 409
        assert r2.json()["detail"] == "replay_arena_conflict"

        # Dual-team exclusive bindings suppress private earnings rather than leaking opponent side
        norm = normalize_results(raw, _constants())
        dual_doc = _match_doc("owner_dual", "m_dual", uploader, rows, "")
        apply_replay_results(
            dual_doc,
            norm,
            expected_map={},
            ships_meta={},
            pop_baselines=None,
            owner_exclusive_account_ids={uploader["account_db_id"], enemy["account_db_id"]},
        )
        for p in dual_doc["players"]:
            assert "earned_xp" not in p
            assert "earned_credits" not in p
    finally:
        dbm.close()


def test_replay_unavailable_solo_and_teammate_coordination(tmp_path: Path) -> None:
    """Concluded local incomplete replay enforces mutual verified team checks, hides stranger names,
    preserves flags across postgame/squad_shared, and pushes targeted WS updates."""
    from wows_bot.services.radar import (
        TEAMMATE_REPLAY_WAIT_WINDOW_SECONDS,
        _preserve_replay_coverage,
    )

    client, container, dbm = _build_api(tmp_path)
    try:
        raw = _raw()
        raw["arenaUniqueID"] = 777001
        rows = normalize_results(raw, _constants())["players"]
        player_a = next(r for r in rows if r["account_db_id"] == raw["accountDBID"])
        friendly_others = [r for r in rows if r["team_id"] == player_a["team_id"] and r is not player_a]
        player_b = friendly_others[0]  # known guildmate
        player_c = friendly_others[1]  # random same-team desktop user (non-guildmate)
        player_u = friendly_others[2]  # unbound same-team desktop user
        enemy_e = next(r for r in rows if r["team_id"] != player_a["team_id"])

        acc_a = container.accounts.create_email_account(
            email="ua@example.com", password_hash="h", display_name="A", is_approved=True, email_verified=True
        )
        acc_b = container.accounts.create_email_account(
            email="ub@example.com", password_hash="h", display_name="B", is_approved=True, email_verified=True
        )
        acc_c = container.accounts.create_email_account(
            email="uc@example.com", password_hash="h", display_name="C", is_approved=True, email_verified=True
        )
        acc_u = container.accounts.create_email_account(
            email="uu@example.com", password_hash="h", display_name="U", is_approved=True, email_verified=True
        )
        acc_e = container.accounts.create_email_account(
            email="ue@example.com", password_hash="h", display_name="E", is_approved=True, email_verified=True
        )
        # Exclusive WG bindings for A, B, C, E (acc_u intentionally left unbound)
        for acc_obj, p_row in (
            (acc_a, player_a),
            (acc_b, player_b),
            (acc_c, player_c),
            (acc_e, enemy_e),
        ):
            container.repo.bind_account(
                discord_user_id=acc_obj.binding_owner_id,
                realm="na",
                account_id=p_row["account_db_id"],
                nickname=p_row["name"],
            )
        tok_a = container.auth.issue_access_token(acc_a)
        tok_b = container.auth.issue_access_token(acc_b)
        tok_c = container.auth.issue_access_token(acc_c)

        now = int(time.time())

        # 404 on missing match ID
        r_missing = client.post(
            "/api/v1/radar/matches/does_not_exist/replay-unavailable",
            json={"reason": "replay_incomplete_no_results"},
            headers={"Authorization": f"Bearer {tok_a}"},
        )
        assert r_missing.status_code == 404

        # 1. Solo match + enemy (even with falsified client `team="friendly"` on A's doc) + unbound teammate
        battle1_ts = now - 600
        doc_a = _match_doc(acc_a.id, "m_ua", player_a, rows, "", started_at=battle1_ts, status="post_pending")
        for p in doc_a["players"]:
            if p["nickname"] == enemy_e["name"]:
                # Simulate malicious client falsifying relation=1 to probe enemy app presence
                p["team"] = "friendly"
                p["relation"] = 1
            elif p["nickname"] == player_b["name"]:
                p["is_guildmate"] = True
            elif p["nickname"] == player_c["name"]:
                p["is_guildmate"] = False
                p["clan_tag"] = "OTHER"
        doc_e = _match_doc(acc_e.id, "m_ue", enemy_e, rows, "", started_at=battle1_ts, status="post_pending")
        doc_u = _match_doc(acc_u.id, "m_uu", player_u, rows, "", started_at=battle1_ts + 2, status="post_pending")
        container.accounts.save_live_match(doc_a)
        container.accounts.save_live_match(doc_e)
        container.accounts.save_live_match(doc_u)

        res_solo = client.post(
            "/api/v1/radar/matches/m_ua/replay-unavailable",
            json={"reason": "replay_incomplete_no_results", "file_name": "20261202_Musashi.wowsreplay"},
            headers={"Authorization": f"Bearer {tok_a}"},
        )
        assert res_solo.status_code == 200
        cov_solo = res_solo.json()["match"]["coverage"]
        assert cov_solo["local_replay_unavailable"] is True
        assert cov_solo["local_replay_file_name"] == "20261202_Musashi.wowsreplay"
        # Neither enemy (even with forged friendly label) nor unbound teammate may appear!
        assert cov_solo["pending_teammate_count"] == 0
        assert cov_solo["pending_teammate_replays"] == []
        assert cov_solo["teammate_wait_until"] is None

        # Marker survives _preserve_replay_coverage when WG post-game poll recomputes coverage
        recomputed = _preserve_replay_coverage({"exact_count": 20, "total_humans": 24}, cov_solo)
        assert recomputed["local_replay_unavailable"] is True
        assert recomputed["local_replay_file_name"] == "20261202_Musashi.wowsreplay"

        # 2. Add random non-guildmate ally C -> count=1, NO stranger nickname disclosed!
        doc_c = _match_doc(acc_c.id, "m_uc", player_c, rows, "", started_at=battle1_ts + 4, status="post_pending")
        container.accounts.save_live_match(doc_c)

        detail_c = client.get("/api/v1/radar/matches/m_ua", headers={"Authorization": f"Bearer {tok_a}"})
        assert detail_c.status_code == 200
        cov_c = detail_c.json()["match"]["coverage"]
        assert cov_c["pending_teammate_count"] == 1
        assert cov_c["pending_teammate_replays"] == []  # Stranger's nickname MUST NOT leak
        assert cov_c["teammate_wait_until"] == doc_a["started_at"] + TEAMMATE_REPLAY_WAIT_WINDOW_SECONDS

        # 3. Add known guildmate B -> count=2, only guildmate B's nickname exposed
        doc_b = _match_doc(acc_b.id, "m_ub", player_b, rows, "", started_at=battle1_ts + 5, status="post_pending")
        container.accounts.save_live_match(doc_b)

        list_a = client.get("/api/v1/radar/matches", headers={"Authorization": f"Bearer {tok_a}"})
        assert list_a.status_code == 200
        item_a = next(m for m in list_a.json()["matches"] if m["id"] == "m_ua")
        assert item_a["coverage"]["local_replay_unavailable"] is True
        assert item_a["coverage"]["pending_teammate_count"] == 2
        assert item_a["coverage"]["pending_teammate_replays"] == [player_b["name"]]

        # Capture targeted WS notifications sent to acc_a when acc_b also exits early
        ws_events: list[dict] = []
        orig_pub = container.events.publish_to_account

        def _capture_pub(account_id: str, payload: dict) -> None:
            if account_id == acc_a.id:
                ws_events.append(payload)
            orig_pub(account_id, payload)

        container.events.publish_to_account = _capture_pub  # type: ignore[method-assign]

        res_b = client.post(
            "/api/v1/radar/matches/m_ub/replay-unavailable",
            json={"reason": "replay_incomplete_no_results"},
            headers={"Authorization": f"Bearer {tok_b}"},
        )
        assert res_b.status_code == 200
        assert res_b.json()["match"]["coverage"]["pending_teammate_count"] == 1
        assert res_b.json()["match"]["coverage"]["pending_teammate_replays"] == []
        # Player A receives lightweight targeted event (only C still pending, no stranger name)
        assert len(ws_events) == 1
        assert ws_events[0]["type"] == "postgame.teammate_replay_status"
        assert ws_events[0]["match_id"] == "m_ua"
        assert ws_events[0]["pending_teammate_count"] == 1
        assert ws_events[0]["pending_teammate_replays"] == []

        # 4. Reopening a partial match via trigger_postgame_check preserves local_replay_unavailable
        partial_a = _match_doc(acc_a.id, "m_part_a", player_a, rows, "", started_at=now - 7200, status="partial")
        partial_a["coverage"]["local_replay_unavailable"] = True
        partial_a["coverage"]["local_replay_file_name"] = "part.wowsreplay"
        partial_a["players"][0]["post_status"] = "unresolved"
        partial_a["players"][0]["pre_ship_snapshot"] = {"battles": 10}
        container.accounts.save_live_match(partial_a)
        assert container.radar.trigger_postgame_check("m_part_a", acc_a.id, lang="zh") is True
        reopened = container.accounts.get_live_match_for_owner("m_part_a", acc_a.id)
        assert reopened is not None
        assert reopened["coverage"]["local_replay_unavailable"] is True
        assert reopened["coverage"]["local_replay_file_name"] == "part.wowsreplay"

        # 5. Expired wait horizon applies unconditionally (even for live / post_pending matches)
        old_ts = now - TEAMMATE_REPLAY_WAIT_WINDOW_SECONDS - 600
        old_a = _match_doc(acc_a.id, "m_old_a", player_a, rows, "", started_at=old_ts, status="post_pending")
        old_a["coverage"]["local_replay_unavailable"] = True
        old_b = _match_doc(acc_b.id, "m_old_b", player_b, rows, "", started_at=old_ts, status="post_pending")
        container.accounts.save_live_match(old_a)
        container.accounts.save_live_match(old_b)
        detail_old = client.get("/api/v1/radar/matches/m_old_a", headers={"Authorization": f"Bearer {tok_a}"})
        assert detail_old.status_code == 200
        assert detail_old.json()["match"]["coverage"]["pending_teammate_count"] == 0
        assert detail_old.json()["match"]["coverage"]["pending_teammate_replays"] == []
        assert detail_old.json()["match"]["coverage"]["teammate_wait_until"] is None

        # 6. Teammate C uploads real replay -> squad_shared upgrades A, clears pending_teammate_*,
        # AND preserves A's local_replay_unavailable because A still lacks personal credits/XP!
        raw_c = copy.deepcopy(raw)
        raw_c["accountDBID"] = player_c["account_db_id"]
        r_up_c = client.post(
            "/api/v1/radar/matches/m_uc/replay-results",
            json={"client_version": CLIENT_VERSION, "results": raw_c, "source": "watcher"},
            headers={"Authorization": f"Bearer {tok_c}"},
        )
        assert r_up_c.status_code == 200, r_up_c.text
        a_after_squad = container.accounts.get_live_match_for_owner("m_ua", acc_a.id)
        assert a_after_squad is not None
        assert a_after_squad["coverage"]["result_source"] == "replay"
        assert a_after_squad["coverage"]["replay_source"] == "squad_shared"
        assert a_after_squad["coverage"]["local_replay_unavailable"] is True
        assert "pending_teammate_replays" not in a_after_squad["coverage"]
        assert "pending_teammate_count" not in a_after_squad["coverage"]

        # Own upload by A clears local_replay_unavailable (and populates A's earnings)
        r_up_a = client.post(
            "/api/v1/radar/matches/m_ua/replay-results",
            json={"client_version": CLIENT_VERSION, "results": raw, "source": "manual"},
            headers={"Authorization": f"Bearer {tok_a}"},
        )
        assert r_up_a.status_code == 200, r_up_a.text
        assert "local_replay_unavailable" not in r_up_a.json()["match"]["coverage"]

        # 7. Owner-only upload (arenaUniqueID=0) by verified teammate notifies waiting ally to stop waiting
        ws_events.clear()
        doc_a2 = _match_doc(acc_a.id, "m_ua2", player_a, rows, "", started_at=now - 60, status="post_pending")
        doc_a2["coverage"]["local_replay_unavailable"] = True
        doc_b2 = _match_doc(acc_b.id, "m_ub2", player_b, rows, "", started_at=now - 60, status="post_pending")
        container.accounts.save_live_match(doc_a2)
        container.accounts.save_live_match(doc_b2)
        raw_no_arena = copy.deepcopy(raw)
        raw_no_arena["accountDBID"] = player_b["account_db_id"]
        raw_no_arena["arenaUniqueID"] = 0
        r_owner_only = client.post(
            "/api/v1/radar/matches/m_ub2/replay-results",
            json={"client_version": CLIENT_VERSION, "results": raw_no_arena, "source": "manual"},
            headers={"Authorization": f"Bearer {tok_b}"},
        )
        assert r_owner_only.status_code == 200, r_owner_only.text
        wait_notifs = [ev for ev in ws_events if ev.get("type") == "postgame.teammate_replay_status" and ev.get("match_id") == "m_ua2"]
        assert len(wait_notifs) == 1
        assert wait_notifs[0]["pending_teammate_count"] == 0
    finally:
        dbm.close()


def test_self_only_breakdown_requires_owner_bound_replay_account() -> None:
    from wows_bot.services.radar import serialize_match_for_client

    raw = _raw()
    norm = normalize_results(raw, _constants())
    rows = norm["players"]
    uploader = next(r for r in rows if r["account_db_id"] == raw["accountDBID"])
    mate = next(r for r in rows if r["team_id"] == uploader["team_id"] and r is not uploader)
    bd = {"premium_type": 2, "credits": {"net": 1}}
    norm["private"][str(uploader["account_db_id"])].update({"breakdown": bd, "free_xp": 300})
    norm["private"][str(mate["account_db_id"])] = {"credits": 5, "xp": 6, "free_xp": 7, "breakdown": {"premium_type": 1}}

    # Owner bound to uploader, doc correctly marks uploader as self -> breakdown on that row only.
    doc = _match_doc("owner_u", "m_ok", uploader, rows, "")
    apply_replay_results(doc, norm, expected_map={}, ships_meta={}, pop_baselines=None,
                         owner_exclusive_account_ids={uploader["account_db_id"]})
    me = next(p for p in doc["players"] if p["is_self"])
    assert me["earned_breakdown"] == bd and me["earned_free_xp"] == 300
    out = serialize_match_for_client(doc)
    assert sum(1 for p in out["players"] if "earned_breakdown" in p) == 1

    # Client roster wrongly marks the teammate as self: the teammate's premium/booster detail never projects.
    forged = _match_doc("owner_u", "m_forged_self", mate, rows, "")
    apply_replay_results(forged, norm, expected_map={}, ships_meta={}, pop_baselines=None,
                         owner_exclusive_account_ids={uploader["account_db_id"]})
    assert all("earned_breakdown" not in p and "earned_free_xp" not in p for p in forged["players"])

    # A later merge without detail clears the stale projection.
    norm2 = copy.deepcopy(norm)
    norm2["private"][str(uploader["account_db_id"])].pop("breakdown")
    apply_replay_results(doc, norm2, expected_map={}, ships_meta={}, pop_baselines=None,
                         owner_exclusive_account_ids={uploader["account_db_id"]})
    me = next(p for p in doc["players"] if p["is_self"])
    assert "earned_breakdown" not in me


def test_null_objective_columns_never_prove_a_capture_less_lobby() -> None:
    from wows_bot.services.rating import compute_match_xp_context

    consts = _constants()
    idx = consts["CLIENT_PUBLIC_RESULTS_INDICES"]

    def lobby_zero(mutate) -> bool | None:
        raw = _raw()
        for row in raw["playersPublicInfo"].values():
            mutate(row)
        out = normalize_results(raw, consts)
        return compute_match_xp_context(out["players"], duration_sec=900)["lobby_objective_zero"]

    def zero_all(row: list) -> None:
        for f in ("cp_capture_points", "cp_dropped_points", "capture_points", "dropped_capture_points"):
            if f in idx:
                row[idx[f]] = 0

    def null_cp(row: list) -> None:
        zero_all(row)
        row[idx["cp_capture_points"]] = None
        row[idx["cp_dropped_points"]] = None

    assert lobby_zero(zero_all) is True
    assert lobby_zero(null_cp) is None
    # Real data in the fixture has captures.
    assert lobby_zero(lambda row: None) is False
    # Nulls still normalise to 0.0, so stored public fingerprints are unchanged.
    raw = _raw()
    for row in raw["playersPublicInfo"].values():
        null_cp(row)
    assert all(p["cp_capture_points"] == 0.0 and p["cp_objectives_null"] for p in normalize_results(raw, consts)["players"])


def test_v6_killer_weapon_uses_damage_stat_weapon_enum_and_dbomb_category() -> None:
    """Real 15.10 fixture proves killer_weapon is DamageStatWeapon (not DEATH_REASONS), and received_damage_dbomb -> depth_charge."""
    consts = _constants()
    idx = consts["CLIENT_PUBLIC_RESULTS_INDICES"]
    out = normalize_results(_raw(), consts)
    by_id = {p["account_db_id"]: p for p in out["players"]}

    # Verified against actual received/dealt damage in replay_results_15_10.json:
    assert by_id[1007]["killer_weapon"] == "TORPEDO_DEEP"  # 59 (absent from DEATH_REASONS)
    assert by_id[1020]["killer_weapon"] == "BOMB_HE"       # 11 (was wrongly SEA_MINE)
    assert by_id[1018]["killer_weapon"] == "HE_SHELL"      # 2  (was wrongly ATBA)
    assert by_id[1005]["killer_weapon"] == "AP_SHELL"      # 1  (was generic ARTILLERY)
    assert by_id[1019]["killer_weapon"] == "TORPEDO"       # 7  (was wrongly RAM)
    assert by_id[1003]["killer_weapon"] == "BURNING"       # 17 (was wrongly AP_SHELL)
    assert by_id[1001]["killer_weapon"] == "ATBA_HE"       # 4  (was wrongly BOMB)
    assert by_id[1008]["killer_weapon"] is None            # survived
    assert out["first_blood"]["weapon"] == "TORPEDO_DEEP"

    # Ship-dropped depth charges received (`received_damage_dbomb`) categorize under `depth_charge`, not `other`.
    raw_dbomb = _raw()
    raw_dbomb["playersPublicInfo"]["1015"][idx["received_damage_dbomb"]] = 4500
    out_dbomb = normalize_results(raw_dbomb, consts)
    p15 = next(p for p in out_dbomb["players"] if p["account_db_id"] == 1015)
    assert p15["received_damage_breakdown"]["depth_charge"] == 4500
    assert "other" not in p15["received_damage_breakdown"]

    # v6 upload heals poisoned v5 killer_weapon / received_damage_breakdown / kill_feed without 409 conflict.
    v5_existing = copy.deepcopy(out_dbomb)
    v5_existing["normalization_version"] = 5
    for p in v5_existing["players"]:
        if p["account_db_id"] == 1003:
            p["killer_weapon"] = "AP_SHELL"  # old DEATH_REASONS bug for id 17
        if p["account_db_id"] == 1015:
            p["received_damage_breakdown"] = {"ap": 23650, "other": 4500}
    v5_existing["kill_feed"] = [{**d, "weapon": "SEA_MINE"} for d in v5_existing["kill_feed"]]
    merged = merge_results(v5_existing, out_dbomb)
    assert merged["normalization_version"] == NORMALIZATION_VERSION == 6
    m_by_id = {p["account_db_id"]: p for p in merged["players"]}
    assert m_by_id[1003]["killer_weapon"] == "BURNING"
    assert m_by_id[1015]["received_damage_breakdown"]["depth_charge"] == 4500
    assert merged["first_blood"]["weapon"] == "TORPEDO_DEEP"
