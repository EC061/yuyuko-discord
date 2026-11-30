"""Replay battle-results ingestion: field-name resolution, sanity checks, cross-squad sharing."""

from __future__ import annotations

import copy
import json
import time
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx

from wows_bot.clients.wg_api import WGApiClient
from wows_bot.db.accounts_repo import AccountsRepository
from wows_bot.db.repository import Repository
from wows_bot.db.schema import DatabaseManager
from wows_bot.services.events import EventBus
from wows_bot.services.radar import RadarService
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


def _match_doc(owner_id: str, match_id: str, self_row: dict[str, Any], rows: list[dict[str, Any]], hidden: str) -> dict:
    now = int(time.time())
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
        "started_at": now - 900,
        "ended_at": None,
        "deadline_at": now + 900,
        "status": "post_pending",
        "outcome": "unknown",
        "rating_model_version": "v1",
        "coverage": {},
        "summary": {},
        "players": players,
        "created_at": now - 900,
        "updated_at": now - 900,
    }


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
