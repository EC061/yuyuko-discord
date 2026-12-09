"""Tests for 5-minute persistent stale-while-revalidate caching and Post-Game/Feed score consistency."""

from __future__ import annotations

import asyncio
import copy
import json
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from wows_bot.clients.wg_api import WGApiClient, WGApiError
from wows_bot.clients.yuyuko_rank import YuyukoRankClient
from wows_bot.config import Settings
from wows_bot.db.accounts_repo import AccountsRepository
from wows_bot.db.repository import BattleRecordInput, Repository, ShipMeta
from wows_bot.db.schema import DatabaseManager
from wows_bot.db.wg_auth_repo import WgAuthRepository
from wows_bot.services.festive.service import FestiveService
from wows_bot.services.poller import PollerService, ShipsStatsLagError
from wows_bot.services.pr import ExpectedShipValues, calculate_pr_single_ship
from wows_bot.services.queries import HiddenProfileError, QueryService
from wows_bot.services.radar import apply_replay_results
from wows_bot.services.replay_results import (
    BUNDLED_DIR,
    NORMALIZATION_VERSION,
    V2_PLAYER_BACKFILL_FIELDS,
    merge_results,
    normalize_results,
    verify_results_xp_multiplier,
)
from wows_bot.services.stats_builder import select_matching_battle_score
from wows_bot.services.token_crypto import snapshot_aad, token_aad
from wows_bot.services.wg_auth import WgAuthService
from wows_bot.services.worker import WorkerRunner

FIXTURE = Path(__file__).parent / "fixtures" / "replay_results_15_10.json"
BUILD = 13533378
TEST_KEY = "QUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUE="


def _raw_replay() -> dict:
    return json.loads(FIXTURE.read_text())


def _constants() -> dict:
    return json.loads((BUNDLED_DIR / f"{BUILD}.json").read_text())


# ---------------------------------------------------------------------------
# 1. Persistent 5-minute SWR cache in QueryService (Overview, Recent, Ship)
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_query_service_persistent_5min_swr_cache(tmp_path: Path) -> None:
    dbm = DatabaseManager(tmp_path / "cache.db").open()
    try:
        repo = Repository(dbm)
        accounts = AccountsRepository(dbm)
        sid = 4178523856
        aid = 7001
        repo.upsert_ships([
            ShipMeta(sid, "Satsuma", "萨摩", 11, "Battleship", "japan", False, True, "", "", ""),
        ])
        now = int(time.time())
        repo.upsert_pr_expected_snapshot(
            {sid: ExpectedShipValues(sid, 100_000, 1.0, 50.0)}, fetched_at=now
        )
        daily_date = (datetime.now(tz=UTC) - timedelta(days=7)).date().isoformat()
        repo.save_ship_snapshots(
            "na",
            aid,
            {sid: {"pvp": {"battles": 10, "wins": 5, "damage_dealt": 1_000_000, "frags": 10}}},
            last_battle_time=now - 3600,
            daily_snapshot_date=daily_date,
        )

        wg = MagicMock()
        yuyuko = YuyukoRankClient("https://example.invalid", enabled=False)

        v1_info = {aid: {"account_id": aid, "nickname": "CachedAce", "last_battle_time": now - 60}}
        v1_ships = [{
            "ship_id": sid,
            "pvp": {
                "battles": 12, "wins": 7, "damage_dealt": 1_300_000, "frags": 14,
                "survived_battles": 7, "xp": 15_000, "damage_scouting": 200_000, "art_agro": 12_000_000,
            },
        }]
        wg.get_accounts_info_batch = AsyncMock(return_value=v1_info)
        wg.get_account_ships_stats = AsyncMock(return_value=v1_ships)
        wg.get_account_clan = AsyncMock(return_value={"tag": "SQ8", "name": "Squad 8"})

        qs1 = QueryService(repo, wg, yuyuko, accounts_repo=accounts)
        ov1 = await qs1.get_player_overview("na", aid, lang="en")
        assert ov1["nickname"] == "CachedAce"
        assert ov1["pvp"]["battles"] == 12
        assert ov1["cached_at"] > 0
        assert wg.get_accounts_info_batch.await_count == 1
        assert wg.get_account_ships_stats.await_count == 1
        assert wg.get_account_clan.await_count == 1

        # Simulate server restart (fresh QueryService): overview, recent, and ship all serve from SQLite with 0 WG calls!
        wg2 = MagicMock()
        wg2.get_accounts_info_batch = AsyncMock(side_effect=AssertionError("should not hit WG"))
        wg2.get_account_ships_stats = AsyncMock(side_effect=AssertionError("should not hit WG"))
        wg2.get_account_clan = AsyncMock(side_effect=AssertionError("should not hit WG"))
        qs2 = QueryService(repo, wg2, yuyuko, accounts_repo=accounts)

        ov2 = await qs2.get_player_overview("na", aid, lang="en")
        rec2 = await qs2.get_recent_stats("na", aid, "CachedAce", days=7, lang="en")
        ship2 = await qs2.get_ship_stats("na", aid, "CachedAce", repo.get_ships_map([sid])[sid], lang="en")
        assert ov2["pvp"]["battles"] == 12
        assert rec2 is not None and rec2["summary"]["battles"] == 2
        assert ship2["pvp"]["battles"] == 12

        # Age cache past 5 minutes (305s old): serves stale snapshot IMMEDIATELY and refreshes in background!
        with dbm.db.transaction() as tx:
            tx.execute(
                "UPDATE wg_account_stats_cache SET fetched_at = ? WHERE realm = 'na' AND account_id = ?",
                [now - 305, aid],
            )
        refreshed_evt = asyncio.Event()
        v2_ships = [{
            "ship_id": sid,
            "pvp": {
                "battles": 15, "wins": 9, "damage_dealt": 1_700_000, "frags": 18,
                "survived_battles": 9, "xp": 20_000, "damage_scouting": 250_000, "art_agro": 15_000_000,
            },
        }]

        async def _slow_ships(*_a, **_k):
            await asyncio.sleep(0.02)
            refreshed_evt.set()
            return v2_ships

        wg3 = MagicMock()
        wg3.get_accounts_info_batch = AsyncMock(return_value=v1_info)
        wg3.get_account_ships_stats = AsyncMock(side_effect=_slow_ships)
        wg3.get_account_clan = AsyncMock(return_value={"tag": "SQ8", "name": "Squad 8"})
        qs3 = QueryService(repo, wg3, yuyuko, accounts_repo=accounts)

        ov_stale = await qs3.get_player_overview("na", aid, lang="en")
        # Served immediately from cached 12-battle state before background refresh finishes!
        assert ov_stale["pvp"]["battles"] == 12
        await asyncio.wait_for(refreshed_evt.wait(), timeout=2.0)
        # Allow task completion & DB write
        await asyncio.sleep(0.05)
        ov_fresh = await qs3.get_player_overview("na", aid, lang="en")
        assert ov_fresh["pvp"]["battles"] == 15

        # Explicit force_refresh falls back to cached data if WG is down
        wg4 = MagicMock()
        wg4.get_accounts_info_batch = AsyncMock(side_effect=WGApiError("wg_down"))
        qs4 = QueryService(repo, wg4, yuyuko, accounts_repo=accounts)
        ov_fallback = await qs4.get_player_overview("na", aid, lang="en", force_refresh=True)
        assert ov_fallback["pvp"]["battles"] == 15
        with dbm.db.transaction() as tx:
            tx.execute(
                "UPDATE wg_account_stats_cache SET fetched_at = ? WHERE realm = 'na' AND account_id = ?",
                [now - 15 * 86400, aid],
            )
        with pytest.raises(WGApiError, match="wg_down"):
            await qs4.get_player_overview("na", aid, lang="en", force_refresh=True)
        await qs3.cancel_background_tasks()
    finally:
        dbm.close()


# ---------------------------------------------------------------------------
# 2. Authorized Festive Port: instantaneous serve + 5-minute background refresh
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_festive_authed_port_instant_and_5min_swr(tmp_path: Path) -> None:
    settings = Settings(
        db_path=tmp_path / "festive_swr.db",
        wg_application_id="test_wg_key",
        wg_openid_enabled=True,
        wg_token_keys=f"k1:{TEST_KEY}",
        wg_port_cache_seconds=300,
    )
    dbm = DatabaseManager(settings.db_path).open()
    wg = WGApiClient(settings.wg_application_id, rate_per_sec=200.0)
    try:
        repo = Repository(dbm)
        wg_repo = WgAuthRepository(dbm)
        wg_auth = WgAuthService(settings, wg_repo, wg)
        festive = FestiveService(repo, wg, wg_auth)
        assert wg_auth.cipher is not None

        repo.upsert_ships([
            ShipMeta(1001, "T5Ship", "五级船", 5, "Cruiser", "usa", False, False, "", "", ""),
            ShipMeta(1002, "T8Ship", "八级船", 8, "Battleship", "usa", False, False, "", "", ""),
            ShipMeta(1003, "T10Ship", "十级船", 10, "Destroyer", "usa", False, False, "", "", ""),
        ])
        now = int(time.time())
        aid = 99001
        row_id = wg_repo.new_row_id()
        tkid, tct = wg_auth.cipher.encrypt_str("tok-live", aad=token_aad(row_id, "na", aid))
        wg_repo.upsert_authorization(
            row_id=row_id,
            origin="prod",
            wg_application_id_hash=settings.wg_application_id_hash,
            realm="na",
            wg_account_id=aid,
            nickname="PortCaptain",
            owner_key="app:u1",
            token_kid=tkid,
            token_ct=tct,
            token_expires_at=now + 10 * 86400,
        )
        init_payload = {
            "port": [1001, 1002],
            "gold": 2500,
            "credits": 5_000_000,
            "free_xp": 120_000,
            "nickname": "PortCaptain",
        }
        skid, sct = wg_auth.cipher.encrypt_json(init_payload, aad=snapshot_aad(row_id, "na", aid))
        wg_repo.upsert_snapshot(
            realm="na",
            wg_account_id=aid,
            authorization_id=row_id,
            payload_kid=skid,
            payload_ct=sct,
            ship_count=2,
        )
        # Seed cached public stats so sold-ship check also needs 0 WG calls
        repo.upsert_account_stats_cache(
            "na",
            aid,
            account_info={"account_id": aid, "nickname": "PortCaptain", "hidden_profile": False},
            ships_stats=[{"ship_id": 1001, "pvp": {"battles": 5}}, {"ship_id": 1003, "pvp": {"battles": 3}}],
            clan={"tag": "SQ8"},
            fetched_at=now,
        )

        # Fresh (<5 min): zero WG network calls!
        wg.get_account_private = AsyncMock(side_effect=AssertionError("should not call WG when fresh"))
        wg.get_account_ships_stats = AsyncMock(side_effect=AssertionError("should not call WG when fresh"))
        wg.get_account_clan = AsyncMock(side_effect=AssertionError("should not call WG when fresh"))

        snap = await festive.build_snapshot(
            realm="na",
            account_id=aid,
            nickname="PortCaptain",
            caller_owner_key="app:u1",
            allow_private=True,
            include_wallet=True,
            force_refresh=False,
        )
        assert snap["target"]["mode"] == "authorized"
        assert snap["target"]["stale"] is False
        assert snap["private_wallet"]["gold"] == 2500
        assert [s["ship_id"] for s in snap["sold_tech_tree_ships"]] == [1003]
        bf = snap["santa_pool"]["battle_forged_ship"]
        assert bf["ship_id"] == 3298768880 and bf["owned"] is False and bf["name_en"] == "New Jersey BF"

        # Age private snapshot past 1 hour (2h old): MUST still return stale=False + refreshing=True
        # on an active authorization (never falsely prompting re-auth!) and refresh in background!
        with dbm.db.transaction() as tx:
            tx.execute(
                "UPDATE wg_private_snapshots SET fetched_at = ? WHERE realm = 'na' AND wg_account_id = ?",
                [now - 7200, aid],
            )
        refreshed_evt = asyncio.Event()

        async def _slow_private(*_a, **_k):
            await asyncio.sleep(0.02)
            refreshed_evt.set()
            return {
                "nickname": "PortCaptain",
                "private": {"port": [1001, 1002, 1003], "gold": 9999, "credits": 6_000_000, "free_xp": 150_000},
            }

        wg.get_account_private = AsyncMock(side_effect=_slow_private)
        snap_swr = await festive.build_snapshot(
            realm="na",
            account_id=aid,
            nickname="PortCaptain",
            caller_owner_key="app:u1",
            allow_private=True,
            include_wallet=True,
            force_refresh=False,
        )
        # Returned instantaneously with cached 2500 gold (not blocked on slow WG fetch)
        assert snap_swr["target"]["mode"] == "authorized"
        assert snap_swr["target"]["stale"] is False
        assert snap_swr["target"]["refreshing"] is True
        assert snap_swr["private_wallet"]["gold"] == 2500

        await asyncio.wait_for(refreshed_evt.wait(), timeout=2.0)
        await asyncio.sleep(0.05)

        snap_after = await festive.build_snapshot(
            realm="na",
            account_id=aid,
            nickname="PortCaptain",
            caller_owner_key="app:u1",
            allow_private=True,
            include_wallet=True,
            force_refresh=False,
        )
        assert snap_after["target"]["stale"] is False
        assert snap_after["target"]["refreshing"] is False
        assert snap_after["private_wallet"]["gold"] == 9999
        await wg_auth.cancel_background_tasks()
        await festive.cancel_background_tasks()
    finally:
        await wg.aclose()
        dbm.close()


# ---------------------------------------------------------------------------
# 3. Replay Team-0 win XP verification + v1->v3 backfill
# ---------------------------------------------------------------------------
def test_replay_xp_verified_when_team_zero_wins() -> None:
    """Regression: team_id=0 must NOT be treated as falsy (-1) in _verify_xp_multiplier."""
    raw = _raw_replay()
    consts = _constants()
    idx = consts["CLIENT_PUBLIC_RESULTS_INDICES"]
    common_names = consts["COMMON_RESULTS"]
    # Flip winner_team_id to 0 and adjust exp = 1.5 * raw_exp for team 0, 1.0 * raw_exp for team 1
    raw["commonList"][common_names.index("winner_team_id")] = 0
    for row in raw["playersPublicInfo"].values():
        raw_xp = int(row[idx["raw_exp"]])
        if int(row[idx["team_id"]]) == 0:
            row[idx["exp"]] = int(round(raw_xp * 1.5))
        else:
            row[idx["exp"]] = raw_xp

    out = normalize_results(raw, consts)
    assert out["winner_team_id"] == 0
    assert out["xp_verified"] is True

    # Ensure apply_replay_results produces replay_verified (Tier A) with Base XP factor X!
    players = [
        {
            "team": "friendly" if p["team_id"] == 0 else "enemy",
            "is_self": p["account_db_id"] == out["uploader_account_db_id"],
            "is_bot": False,
            "account_id": p["account_db_id"],
            "nickname": p["name"],
            "ship_id": p["ship_id"],
            "ship_tier": 10,
            "ship_type": "Battleship",
            "hidden_profile": False,
            "predicted_rating": 5.5,
            "post_status": "pending",
        }
        for p in out["players"]
    ]
    match_doc = {
        "id": "m-team0",
        "realm": "na",
        "match_group": "pvp",
        "started_at": int(time.time()),
        "status": "post_pending",
        "outcome": "unknown",
        "coverage": {},
        "players": players,
    }
    expected_map = {p["ship_id"]: ExpectedShipValues(p["ship_id"], 80_000, 0.9, 50.0) for p in out["players"]}
    ships_meta = {
        p["ship_id"]: ShipMeta(p["ship_id"], f"Ship{p['ship_id']}", f"船{p['ship_id']}", 10, "Battleship", "usa", False, False, "", "", "")
        for p in out["players"]
    }
    score_rows: list[dict] = []
    apply_replay_results(
        match_doc,
        out,
        expected_map=expected_map,
        ships_meta=ships_meta,
        pop_baselines={},
        score_rows=score_rows,
    )
    verified_players = [p for p in match_doc["players"] if p.get("signal_tier") == "replay_verified"]
    assert len(verified_players) == len(out["players"])
    assert all(any(f["key"] == "X" for f in p["actual_breakdown"]["factors"]) for p in verified_players)
    assert all(r["signal_tier"] == "replay_verified" for r in score_rows)


def test_merge_results_backfills_raw_xp_and_xp_verified() -> None:
    v3 = normalize_results(_raw_replay(), _constants())
    v1 = copy.deepcopy(v3)
    v1.pop("normalization_version", None)
    v1.pop("battle_context", None)
    v1.pop("xp_verified", None)
    for p in v1["players"]:
        for f in V2_PLAYER_BACKFILL_FIELDS:
            p.pop(f, None)
    existing = merge_results(None, v1)
    assert "xp_verified" not in existing
    assert existing["players"][0].get("raw_xp") is None

    raw_b = _raw_replay()
    raw_b["accountDBID"] = 1021
    incoming = normalize_results(raw_b, _constants())
    merged = merge_results(existing, incoming)
    assert merged["xp_verified"] is True
    assert all(p.get("raw_xp") is not None for p in merged["players"])


# ---------------------------------------------------------------------------
# 4. Battle Feed & Discord Worker consistency with Post-Game scores
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_battle_feed_and_worker_match_postgame_scores(tmp_path: Path) -> None:
    dbm = DatabaseManager(tmp_path / "consistency.db").open()
    try:
        repo = Repository(dbm)
        accounts = AccountsRepository(dbm)
        sid = 4178523856
        aid_replay_verified = 5001
        aid_replay_fallback = 5002
        aid_radar_api = 5003
        repo.upsert_ships([
            ShipMeta(sid, "Musashi", "武藏", 9, "Battleship", "japan", True, False, "", "", ""),
        ])
        now = int(time.time())
        repo.upsert_pr_expected_snapshot(
            {sid: ExpectedShipValues(sid, 92_161.0, 0.85, 52.0)}, fetched_at=now
        )

        # Record 3 single-battle division records at battle_time = now (12 min after match started_at)
        for aid, nick in [
            (aid_replay_verified, "VerifiedPlayer"),
            (aid_replay_fallback, "FallbackReplayPlayer"),
            (aid_radar_api, "RadarApiPlayer"),
        ]:
            repo.record_battle_and_coalesce(
                BattleRecordInput(
                    realm="na", account_id=aid, nickname=nick, clan_tag="SQ8",
                    ship_id=sid, ship_tier=9, battle_type="pvp_div3", battle_time=now,
                    battles_delta=1, wins_delta=0, survived_delta=0, damage_delta=99_982,
                    frags_delta=0, xp_delta=780, spotting_delta=57_400, potential_delta=1_990_000,
                    planes_delta=0, main_hits_delta=30, main_shots_delta=100, pr_value=799,
                ),
                enqueue_jobs=False,
            )

        # Upsert Post-Game scores played 12 minutes earlier (720s > old 180s window!):
        # 1) replay_verified (arena_unique_id > 0) with corroborated actual_classic_pr
        # 2) replay fallback (arena_unique_id > 0, signal_tier='api_exact') with corroborated actual_classic_pr
        # 3) radar WG API (arena_unique_id == 0, signal_tier='api_exact') in tight window
        accounts.upsert_player_match_scores([
            {
                "realm": "na", "roster_key": "r1", "arena_unique_id": 10001, "account_id": aid_replay_verified,
                "played_at": now - 720, "ship_id": sid, "ship_type": "Battleship", "tier": 9, "mode": "pvp",
                "signal_tier": "replay_verified", "actual_base_xp": 780, "actual_classic_pr": 799,
                "actual_impact_pr": 1340, "actual_rating_v2": 5.75,
            },
            {
                "realm": "na", "roster_key": "r2", "arena_unique_id": 10002, "account_id": aid_replay_fallback,
                "played_at": now - 720, "ship_id": sid, "ship_type": "Battleship", "tier": 9, "mode": "pvp",
                "signal_tier": "api_exact", "actual_base_xp": 780, "actual_classic_pr": 799,
                "actual_impact_pr": 1277, "actual_rating_v2": 5.5,
            },
            {
                "realm": "na", "roster_key": "r3", "arena_unique_id": 0, "account_id": aid_radar_api,
                "played_at": now - 120, "ship_id": sid, "ship_type": "Battleship", "tier": 9, "mode": "pvp",
                "signal_tier": "api_exact", "actual_base_xp": None, "actual_classic_pr": 799,
                "actual_impact_pr": 1150, "actual_rating_v2": 5.1,
            },
        ])

        qs = QueryService(repo, MagicMock(), YuyukoRankClient("https://example.invalid", enabled=False), accounts_repo=accounts)

        g1 = qs.get_last_match_group("na", aid_replay_verified)
        assert g1 is not None
        r1 = next(r for r in g1["records"] if r["account_id"] == aid_replay_verified)
        assert r1["signal_tier"] == "replay_verified"
        assert r1["impact_pr"] == 1340
        assert r1["impact_rating"] == 5.75
        assert r1["base_xp"] == 780

        r2 = next(r for r in g1["records"] if r["account_id"] == aid_replay_fallback)
        assert r2["impact_pr"] == 1277
        assert r2["impact_rating"] == 5.5
        assert r2["base_xp"] == 780

        r3 = next(r for r in g1["records"] if r["account_id"] == aid_radar_api)
        assert r3["signal_tier"] == "api_exact"
        assert r3["impact_pr"] == 1150
        assert r3["impact_rating"] == 5.1

        # Verify worker._handle_render_and_post normalizes pvp_div3 -> pvp and does not raise TypeError
        repo.bind_account(
            discord_user_id="disc-1", realm="na", account_id=aid_replay_verified, nickname="VerifiedPlayer",
            guild_id="guild-1", auto_post_channel_id="chan-1",
        )
        captured_groups: list[dict] = []
        renderer = MagicMock()

        async def _capture_render(group, _ships_meta, lang="zh"):
            captured_groups.append(copy.deepcopy(group))
            return b"PNG"

        renderer.render_match_group = AsyncMock(side_effect=_capture_render)
        deliver = AsyncMock(return_value="msg-1")
        worker = WorkerRunner(
            settings=Settings(db_path=tmp_path / "consistency.db"),
            repo=repo,
            poller=MagicMock(),
            renderer=renderer,
            deliver_image=deliver,
            accounts_repo=accounts,
        )
        await worker._handle_render_and_post(g1["id"])
        assert len(captured_groups) == 1
        w_by_aid = {r["account_id"]: r for r in captured_groups[0]["records"]}
        assert w_by_aid[aid_replay_verified]["signal_tier"] == "replay_verified"
        assert w_by_aid[aid_replay_verified]["impact_pr"] == 1340
        assert w_by_aid[aid_replay_fallback]["impact_pr"] == 1277
        assert w_by_aid[aid_radar_api]["impact_pr"] == 1150
    finally:
        dbm.close()


# ---------------------------------------------------------------------------
# 5. Review regressions: consecutive same-ship isolation, v3->v4 healing,
#    hidden profile cache purge, revocation race, poller lag/clan safety
# ---------------------------------------------------------------------------
def test_v3_poisoned_xp_verified_healed_on_merge_and_read() -> None:
    """Stored v3 team-0 replay with poisoned xp_verified=False heals at read time and on v4 re-upload."""
    raw = _raw_replay()
    consts = _constants()
    idx = consts["CLIENT_PUBLIC_RESULTS_INDICES"]
    common_names = consts["COMMON_RESULTS"]
    raw["commonList"][common_names.index("winner_team_id")] = 0
    for row in raw["playersPublicInfo"].values():
        raw_xp = int(row[idx["raw_exp"]])
        if int(row[idx["team_id"]]) == 0:
            row[idx["exp"]] = round(raw_xp * 1.5)
        else:
            row[idx["exp"]] = raw_xp

    v4_incoming = normalize_results(raw, consts)
    assert v4_incoming["normalization_version"] == NORMALIZATION_VERSION == 6
    assert v4_incoming["xp_verified"] is True

    # Simulate v0.0.7 stored v3 row with poisoned xp_verified=False
    v3_stored = copy.deepcopy(v4_incoming)
    v3_stored["normalization_version"] = 3
    v3_stored["xp_verified"] = False

    # Read-time healing fixes v3 stored rows immediately
    assert verify_results_xp_multiplier(v3_stored) is True

    # Re-upload merge heals stored JSON from v3 -> v4 and flips xp_verified to True
    merged = merge_results(v3_stored, v4_incoming)
    assert merged["normalization_version"] == NORMALIZATION_VERSION
    assert merged["xp_verified"] is True


@pytest.mark.asyncio
async def test_consecutive_same_ship_battles_do_not_cross_contaminate(tmp_path: Path) -> None:
    """Battle 2 in the same ship 15 min later must NOT inherit Battle 1's score when Battle 2 has no score."""
    dbm = DatabaseManager(tmp_path / "consec.db").open()
    try:
        repo = Repository(dbm)
        accounts = AccountsRepository(dbm)
        sid = 4178523856
        aid = 6001
        repo.upsert_ships([
            ShipMeta(sid, "Musashi", "武藏", 9, "Battleship", "japan", True, False, "", "", ""),
        ])
        now = int(time.time())
        repo.upsert_pr_expected_snapshot(
            {sid: ExpectedShipValues(sid, 92_161.0, 0.85, 52.0)}, fetched_at=now
        )

        # Battle 1 at now - 900 (with replay score), Battle 2 at now (no score row yet)
        g1_id = repo.record_battle_and_coalesce(
            BattleRecordInput(
                realm="na", account_id=aid, nickname="ConsecAce", clan_tag="SQ8",
                ship_id=sid, ship_tier=9, battle_type="pvp_solo", battle_time=now - 900,
                battles_delta=1, wins_delta=1, survived_delta=1, damage_delta=140_000,
                frags_delta=2, xp_delta=2100, spotting_delta=20_000, potential_delta=1_800_000,
                planes_delta=0, main_hits_delta=45, main_shots_delta=110, pr_value=1850,
            ),
            enqueue_jobs=False,
        ).match_group_id
        g2_id = repo.record_battle_and_coalesce(
            BattleRecordInput(
                realm="na", account_id=aid, nickname="ConsecAce", clan_tag="SQ8",
                ship_id=sid, ship_tier=9, battle_type="pvp_solo", battle_time=now,
                battles_delta=1, wins_delta=0, survived_delta=0, damage_delta=45_000,
                frags_delta=0, xp_delta=600, spotting_delta=10_000, potential_delta=900_000,
                planes_delta=0, main_hits_delta=15, main_shots_delta=80, pr_value=500,
            ),
            enqueue_jobs=False,
        ).match_group_id
        assert g1_id != g2_id

        # Only Battle 1 has a replay_verified score row (with Battle 1's real classic_pr)
        b1_classic_pr = round(
            calculate_pr_single_ship(
                1, 140_000, 2, 1, ExpectedShipValues(sid, 92_161.0, 0.85, 52.0)
            )
        )
        accounts.upsert_player_match_scores([
            {
                "realm": "na", "roster_key": "r_b1", "arena_unique_id": 20001, "account_id": aid,
                "played_at": now - 900, "ship_id": sid, "ship_type": "Battleship", "tier": 9, "mode": "pvp",
                "signal_tier": "replay_verified", "actual_base_xp": 2100, "actual_classic_pr": b1_classic_pr,
                "actual_impact_pr": 2150, "actual_rating_v2": 8.8,
            },
        ])

        qs = QueryService(repo, MagicMock(), YuyukoRankClient("https://example.invalid", enabled=False), accounts_repo=accounts)
        g1 = repo.get_match_group_with_records(g1_id)
        g2 = repo.get_match_group_with_records(g2_id)
        assert g1 is not None and g2 is not None
        qs.enrich_battle_groups([g2, g1])

        b1_rec = g1["records"][0]
        b2_rec = g2["records"][0]
        assert b1_rec["signal_tier"] == "replay_verified"
        assert b1_rec["impact_pr"] == 2150
        assert b1_rec["base_xp"] == 2100

        # Battle 2 stays api_exact from its own stats, NOT Battle 1's 2150 / 2100 BXP
        assert b2_rec["signal_tier"] == "api_exact"
        assert b2_rec["impact_pr"] != 2150
        assert "base_xp" not in b2_rec

        # Worker rendering Battle 2 alone must ALSO not steal Battle 1's score
        repo.bind_account(
            discord_user_id="disc-consec", realm="na", account_id=aid, nickname="ConsecAce",
            guild_id="g-consec", auto_post_channel_id="c-consec",
        )
        rendered: list[dict] = []
        renderer = MagicMock()
        renderer.render_match_group = AsyncMock(side_effect=lambda grp, _m, lang="zh": rendered.append(copy.deepcopy(grp)) or b"PNG")
        worker = WorkerRunner(
            settings=Settings(db_path=tmp_path / "consec.db"),
            repo=repo,
            poller=MagicMock(),
            renderer=renderer,
            deliver_image=AsyncMock(return_value="m-2"),
            accounts_repo=accounts,
        )
        await worker._handle_render_and_post(g2_id)
        assert len(rendered) == 1
        w_rec = rendered[0]["records"][0]
        assert w_rec["signal_tier"] == "api_exact"
        assert w_rec["impact_pr"] != 2150
        assert "base_xp" not in w_rec

        # Competing tight api_exact (dt=10s) vs far replay_verified (dt=200s): tight api_exact wins
        picked = select_matching_battle_score(
            {"battles_delta": 1, "battle_time": now, "battle_type": "pvp_solo", "ship_id": sid, "classic_pr": 1000},
            [
                {
                    "roster_key": "far_rep", "arena_unique_id": 99, "ship_id": sid, "mode": "pvp",
                    "played_at": now - 200, "signal_tier": "replay_verified",
                    "actual_impact_pr": 1600, "actual_rating_v2": 7.0, "actual_classic_pr": 1000,
                },
                {
                    "roster_key": "close_api", "arena_unique_id": 0, "ship_id": sid, "mode": "pvp",
                    "played_at": now - 10, "signal_tier": "api_exact",
                    "actual_impact_pr": 1050, "actual_rating_v2": 4.8, "actual_classic_pr": 1000,
                },
            ],
        )
        assert picked is not None
        assert picked["roster_key"] == "close_api"
    finally:
        dbm.close()


@pytest.mark.asyncio
async def test_hidden_profile_purges_caches_and_blocks_all_views(tmp_path: Path) -> None:
    """When a cached account becomes hidden, Poller/QueryService/PortResolver purge caches and enforce hidden_profile."""
    dbm = DatabaseManager(tmp_path / "hidden.db").open()
    try:
        repo = Repository(dbm)
        accounts = AccountsRepository(dbm)
        aid = 7001
        sid = 4179605456
        repo.upsert_ships([
            ShipMeta(sid, "Satsuma", "萨摩", 11, "Battleship", "japan", False, True, "", "", ""),
        ])
        now = int(time.time())
        repo.upsert_pr_expected_snapshot({sid: ExpectedShipValues(sid, 120_000.0, 1.0, 50.0)}, fetched_at=now)
        repo.bind_account(
            discord_user_id="disc-h", realm="na", account_id=aid, nickname="NowHidden",
            guild_id="g-h", auto_post_channel_id="c-h",
        )
        yesterday = (datetime.now(tz=UTC) - timedelta(days=1)).strftime("%Y-%m-%d")
        repo.save_ship_snapshots(
            "na", aid, {sid: {"pvp": {"battles": 10, "wins": 5, "damage_dealt": 1_000_000, "frags": 10}}},
            last_battle_time=now - 86400, mark_seeded=True, daily_snapshot_date=yesterday,
        )
        repo.upsert_account_stats_cache(
            "na", aid,
            account_info={"account_id": aid, "nickname": "NowHidden", "hidden_profile": False, "statistics": {"pvp": {"battles": 12}}},
            ships_stats=[{"ship_id": sid, "pvp": {"battles": 12, "wins": 7, "damage_dealt": 1_400_000, "frags": 14, "survived_battles": 8, "xp": 20000, "planes_killed": 0, "max_damage_dealt": 200000, "max_frags_battle": 3, "max_xp": 2500, "main_battery": {"hits": 500, "shots": 1500}}}],
            clan={"tag": "HID"},
            fetched_at=now,
        )

        # Poller observes hidden_profile=True -> marks tracked hidden AND purges wg_account_stats_cache
        wg_hidden = MagicMock()
        wg_hidden.get_accounts_info_batch = AsyncMock(
            return_value={aid: {"account_id": aid, "nickname": "NowHidden", "hidden_profile": True}}
        )
        wg_hidden.get_account_clan = AsyncMock(return_value=None)
        poller = PollerService(
            Settings(db_path=tmp_path / "hidden.db", wg_application_id="test_key"), repo, wg_hidden, MagicMock()
        )
        await poller.poll_realm("na")

        assert repo.get_account_stats_cache("na", aid) is None
        tracked = repo.get_tracked_account("na", aid)
        assert tracked is not None and tracked.hidden_profile is True

        # Re-insert a stale cache row + _recent_live entry to verify QueryService checks visibility and purges both
        repo.upsert_account_stats_cache(
            "na", aid,
            account_info={"account_id": aid, "nickname": "NowHidden", "hidden_profile": False},
            ships_stats=[{"ship_id": sid, "pvp": {"battles": 12}}],
            clan={"tag": "HID"},
            fetched_at=now,
        )
        qs = QueryService(repo, wg_hidden, YuyukoRankClient("https://example.invalid", enabled=False), accounts_repo=accounts)
        qs._recent_live[("na", aid)] = (time.monotonic() + 300, [{"ship_id": sid, "pvp": {"battles": 12}}], {"tag": "HID"})

        with pytest.raises(HiddenProfileError):
            await qs.get_player_overview("na", aid, fallback_nickname="NowHidden")
        assert repo.get_account_stats_cache("na", aid) is None
        assert ("na", aid) not in qs._recent_live

        with pytest.raises(HiddenProfileError):
            await qs.get_ship_stats("na", aid, "NowHidden", repo.get_ships_map([sid])[sid])
        with pytest.raises(HiddenProfileError):
            await qs.get_recent_stats("na", aid, "NowHidden", days=7)

        # PortResolver must NOT upsert an empty hidden row into wg_account_stats_cache
        festive = FestiveService(repo=repo, wg=wg_hidden, wg_auth=None)
        port = await festive.resolver.resolve(
            realm="na", account_id=aid, nickname="NowHidden", allow_private=False, force_refresh=True
        )
        assert port.hidden_profile is True
        assert repo.get_account_stats_cache("na", aid) is None
    finally:
        dbm.close()


@pytest.mark.asyncio
async def test_wg_auth_revocation_during_inflight_refresh_never_resurrects_snapshot(tmp_path: Path) -> None:
    """Revoking a WG authorization while a private port refresh is awaiting WG must NOT write a snapshot."""
    settings = Settings(
        db_path=tmp_path / "revoke_race.db",
        wg_application_id="test_wg_key",
        wg_openid_enabled=True,
        wg_token_keys=f"k1:{TEST_KEY}",
        wg_port_cache_seconds=300,
    )
    dbm = DatabaseManager(settings.db_path).open()
    wg = WGApiClient("test_wg_key")
    try:
        wg_repo = WgAuthRepository(dbm)
        wg_auth = WgAuthService(settings=settings, wg_repo=wg_repo, wg=wg)
        assert wg_auth.cipher is not None
        aid = 888001
        now = int(time.time())
        t_kid, t_ct = wg_auth.cipher.encrypt_str("tok-live", aad=token_aad("auth-race", "na", aid))
        auth_row = wg_repo.upsert_authorization(
            owner_key="app:race", realm="na", wg_account_id=aid, nickname="RaceCap",
            origin="prod", wg_application_id_hash=settings.wg_application_id_hash,
            token_kid=t_kid, token_ct=t_ct, token_expires_at=now + 86400 * 14,
            row_id="auth-race",
        )

        in_wg = asyncio.Event()
        release_wg = asyncio.Event()

        async def _slow_private(*_a, **_kw):
            in_wg.set()
            await release_wg.wait()
            return {"nickname": "RaceCap", "private": {"port": [4179605456], "gold": 5000, "credits": 100, "free_xp": 50}}

        wg.get_account_private = AsyncMock(side_effect=_slow_private)  # type: ignore[method-assign]

        refresh_task = asyncio.create_task(
            wg_auth.get_private_port_payload(
                owner_key="app:race",
                fallback_owner_key=None,
                realm="na",
                wg_account_id=aid,
                force_refresh=True,
            )
        )
        await asyncio.wait_for(in_wg.wait(), timeout=2.0)

        # Revoke authorization while WG call is suspended
        wg_repo.delete_authorization_and_snapshot(
            auth_row.id, realm="na", wg_account_id=aid, audit_actor_id="app:race"
        )
        release_wg.set()

        payload, meta = await refresh_task
        assert payload is None
        assert meta["mode"] == "approximate"
        assert wg_repo.get_snapshot("na", aid) is None
        await wg_auth.cancel_background_tasks()
    finally:
        await wg.aclose()
        dbm.close()


@pytest.mark.asyncio
async def test_poller_cache_update_respects_lag_clan_none_and_monotonic_fetched_at(tmp_path: Path) -> None:
    """Poller must not overwrite cache on ShipsStatsLagError, must not wipe clan on None, and enforces monotonic fetched_at."""
    dbm = DatabaseManager(tmp_path / "poller_cache.db").open()
    try:
        repo = Repository(dbm)
        aid = 9001
        sid = 4179605456
        now = int(time.time())
        repo.upsert_ships([
            ShipMeta(sid, "Satsuma", "萨摩", 11, "Battleship", "japan", False, True, "", "", ""),
        ])
        repo.bind_account(discord_user_id="disc-p", realm="na", account_id=aid, nickname="PollerCap")
        old_snap = {
            sid: {
                "pvp": {"battles": 10, "wins": 5, "damage_dealt": 1_000_000, "frags": 10},
                "pvp_solo": {"battles": 10, "wins": 5, "damage_dealt": 1_000_000, "frags": 10},
            }
        }
        repo.save_ship_snapshots("na", aid, old_snap, last_battle_time=now - 600, mark_seeded=True)
        repo.upsert_account_stats_cache(
            "na", aid,
            account_info={"account_id": aid, "nickname": "PollerCap", "last_battle_time": now - 600},
            ships_stats=[{"ship_id": sid, "pvp": {"battles": 10}, "pvp_solo": {"battles": 10}}],
            clan={"tag": "KEEP"},
            fetched_at=now - 500,
        )

        # 1) Lagging ships/stats raises ShipsStatsLagError and leaves cache untouched
        wg_lag = MagicMock()
        wg_lag.get_account_clan = AsyncMock(return_value=None)
        wg_lag.get_account_ships_stats = AsyncMock(
            return_value=[{"ship_id": sid, "pvp": {"battles": 10}, "pvp_solo": {"battles": 10}}]
        )
        poller = PollerService(Settings(db_path=tmp_path / "poller_cache.db"), repo, wg_lag, MagicMock())
        with pytest.raises(ShipsStatsLagError):
            await poller.process_player_diff("na", aid, nickname="PollerCap", last_battle_time=now, first_seen_at=now)
        after_lag = repo.get_account_stats_cache("na", aid)
        assert after_lag is not None
        assert after_lag["fetched_at"] == now - 500
        assert after_lag["clan"] == {"tag": "KEEP"}

        # 2) Non-lagging update with transient clan=None keeps existing clan tag
        wg_ok = MagicMock()
        wg_ok.get_account_clan = AsyncMock(return_value=None)
        wg_ok.get_account_ships_stats = AsyncMock(
            return_value=[
                {
                    "ship_id": sid,
                    "pvp": {"battles": 11, "wins": 6, "damage_dealt": 1_200_000, "frags": 12},
                    "pvp_solo": {"battles": 11, "wins": 6, "damage_dealt": 1_200_000, "frags": 12},
                }
            ]
        )
        poller2 = PollerService(Settings(db_path=tmp_path / "poller_cache.db"), repo, wg_ok, MagicMock())
        await poller2.process_player_diff("na", aid, nickname="PollerCap", last_battle_time=now, first_seen_at=now)
        after_ok = repo.get_account_stats_cache("na", aid)
        assert after_ok is not None
        assert after_ok["clan"] == {"tag": "KEEP"}
        assert after_ok["ships_stats"][0]["pvp"]["battles"] == 11

        # 3) Out-of-order older write (fetched_at < current) is ignored
        updated = repo.update_account_stats_cache_ships(
            "na", aid, ships_stats=[{"ship_id": sid, "pvp": {"battles": 9}}], fetched_at=now - 1000
        )
        assert updated is False
        still_new = repo.get_account_stats_cache("na", aid)
        assert still_new is not None and still_new["ships_stats"][0]["pvp"]["battles"] == 11
    finally:
        dbm.close()
