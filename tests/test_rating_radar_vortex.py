"""Tests for WG Vortex zh_sg ship names, priority limiter, 0-10 rating math, and radar/post-game."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path

import httpx
import pytest
import respx

from wows_bot.clients.wg_api import PRIORITY_DISCORD, PRIORITY_POLLER, WGApiClient
from wows_bot.db.accounts_repo import AccountsRepository
from wows_bot.db.repository import Repository, ShipMeta
from wows_bot.db.schema import DatabaseManager
from wows_bot.services.events import EventBus
from wows_bot.services.pr import ExpectedShipValues
from wows_bot.services.radar import RadarService, normalize_match_bucket, serialize_match_for_client
from wows_bot.services.rating import (
    pr_to_rating,
    predict_player_rating,
    rate_actual_match,
    summarize_teams_and_briefing,
)


@pytest.mark.asyncio
async def test_vortex_zh_sg_replaces_censored_cn_ship_names_and_backfills() -> None:
    wg = WGApiClient("secret_key", rate_per_sec=500.0)
    try:
        with respx.mock:
            respx.get("https://vortex.worldofwarships.com/api/encyclopedia/en/vehicles/").mock(
                return_value=httpx.Response(
                    200,
                    json={
                        "data": {
                            "4178523856": {
                                "level": 11,
                                "nation": "japan",
                                "tags": ["Battleship", "superShip"],
                                "icons": {"small": "vehicle/small/satsuma.png"},
                                "localization": {
                                    "shortmark": {"en": "Satsuma", "zh_sg": "萨摩", "zh_cn": "鹏"}
                                },
                            },
                            "9990001": {
                                "level": 10,
                                "nation": "usa",
                                "tags": ["Cruiser", "special"],
                                "icons": {"small": "vehicle/small/newship.png"},
                                "localization": {
                                    "shortmark": {"en": "NewTestShip", "zh_sg": "新测试舰"}
                                },
                            },
                        }
                    },
                )
            )
            respx.get("https://api.worldofwarships.com/wows/encyclopedia/ships/").mock(
                side_effect=lambda req: httpx.Response(
                    200,
                    json={
                        "status": "ok",
                        "meta": {"page_total": 1},
                        "data": {
                            "4178523856": {
                                "ship_id": 4178523856,
                                "name": "鹏" if req.url.params.get("language") == "zh-cn" else "Satsuma",
                                "tier": 11,
                                "type": "Battleship",
                                "nation": "japan",
                                "is_premium": False,
                                "is_special": True,
                                "images": {"small": "https://wows-gloss-icons.wgcdn.co/icons/s.png"},
                            }
                        },
                    },
                )
            )
            ships = await wg.fetch_encyclopedia_ships("na")
            by_id = {s.ship_id: s for s in ships}
            assert by_id[4178523856].name_zh == "萨摩"
            assert by_id[4178523856].name_en == "Satsuma"
            assert 9990001 in by_id
            assert by_id[9990001].name_zh == "新测试舰"
            assert by_id[9990001].ship_type == "Cruiser"
    finally:
        await wg.aclose()


@pytest.mark.asyncio
async def test_priority_rate_limiter_prefers_discord_without_starving_poller() -> None:
    wg = WGApiClient("k", rate_per_sec=100.0)
    order: list[str] = []
    try:
        async def _req(tag: str, prio: int) -> None:
            await wg._limiter.acquire(priority=prio)
            order.append(tag)

        # Queue 6 poller requests and 6 discord requests simultaneously
        tasks = [
            asyncio.create_task(_req(f"P{i}", PRIORITY_POLLER)) for i in range(6)
        ] + [
            asyncio.create_task(_req(f"D{i}", PRIORITY_DISCORD)) for i in range(6)
        ]
        await asyncio.gather(*tasks)
        # First high-priority burst finishes early, AND at least one poller runs before all 6 D finish (anti-starvation)
        first_poller_idx = next(i for i, t in enumerate(order) if t.startswith("P"))
        assert first_poller_idx <= 5
        assert sum(1 for t in order[:5] if t.startswith("D")) >= 3
    finally:
        await wg.aclose()


def test_rating_engine_anchors_missing_expected_premium_xp_invariance_and_dead_zone() -> None:
    assert pr_to_rating(1100) == 5.0
    assert pr_to_rating(1750) == 8.0
    assert pr_to_rating(2100) == 9.0

    ships_meta = {
        4178523856: ShipMeta(4178523856, "Satsuma", "萨摩", 11, "Battleship", "japan", False, True, "", "", ""),
        12345: ShipMeta(12345, "BrandNewBB", "新战列", 11, "Battleship", "usa", False, False, "", "", ""),
    }
    expected_map = {
        4178523856: ExpectedShipValues(4178523856, 110000.0, 0.85, 51.0),
    }

    # Missing expected value for ship 12345 must NOT return 0 -> uses tier+class median, confidence='low'
    pred_missing = predict_player_rating(
        ship_id=12345,
        tier=11,
        ship_type="Battleship",
        hidden_profile=False,
        account_battles=2000,
        account_wr=55.0,
        account_pr=1650.0,
        ship_stats={"battles": 10, "win_rate": 60.0, "avg_damage": 120000, "avg_frags": 1.0, "avg_spotting": 20000, "avg_potential": 1600000, "avg_planes": 5},
        class_tier_stats=None,
        expected_map=expected_map,
        ships_meta=ships_meta,
    )
    assert pred_missing["predicted_rating"] is not None
    assert pred_missing["predicted_rating"] > 5.0
    assert pred_missing["confidence"] == "low"

    # Hidden profile -> None, excluded from observed average
    pred_hidden = predict_player_rating(
        ship_id=4178523856,
        tier=11,
        ship_type="Battleship",
        hidden_profile=True,
        account_battles=0,
        account_wr=0.0,
        account_pr=0.0,
        ship_stats=None,
        class_tier_stats=None,
        expected_map=expected_map,
        ships_meta=ships_meta,
    )
    assert pred_hidden["predicted_rating"] is None
    assert pred_hidden["confidence"] == "hidden"

    # Actual rating: Premium XP does NOT enter the function, exact vs diluted gating, +/- 1.5 dead zone
    act_exact = rate_actual_match(
        ship_id=4178523856,
        tier=11,
        ship_type="Battleship",
        battles_delta=1,
        wins_delta=1,
        damage_delta=210000,
        frags_delta=3,
        spotting_delta=30000,
        potential_delta=2200000,
        planes_delta=8,
        attribution_status="exact",
        predicted_rating=5.5,
        expected_map=expected_map,
        ships_meta=ships_meta,
    )
    assert act_exact["actual_rating"] is not None and act_exact["actual_rating"] >= 8.0
    assert act_exact["performance_tag"] == "overperformer"
    assert act_exact["delta"] >= 1.5

    # Diluted multi-battle row suppresses delta & over/underperformer verdict
    act_diluted = rate_actual_match(
        ship_id=4178523856,
        tier=11,
        ship_type="Battleship",
        battles_delta=2,
        wins_delta=2,
        damage_delta=420000,
        frags_delta=6,
        spotting_delta=60000,
        potential_delta=4400000,
        planes_delta=16,
        attribution_status="diluted",
        predicted_rating=5.5,
        expected_map=expected_map,
        ships_meta=ships_meta,
    )
    assert act_diluted["delta"] is None
    assert act_diluted["performance_tag"] is None

    # Team summary excludes hidden players from observed average and reports hidden_count
    summary = summarize_teams_and_briefing(
        [
            {"team": "friendly", "hidden_profile": False, "account_wr": 56.0, "weighted_wr": 55.0, "account_battles": 3000, "predicted_rating": 7.6, "ship_name_zh": "萨摩"},
            {"team": "friendly", "hidden_profile": True, "account_wr": None, "weighted_wr": None, "account_battles": None, "predicted_rating": None, "ship_name_zh": "岛风"},
            {"team": "enemy", "hidden_profile": False, "account_wr": 44.0, "weighted_wr": 44.0, "account_battles": 1200, "predicted_rating": 2.9, "ship_name_zh": "缅因"},
        ],
        lang="zh",
    )
    assert summary["friendly"]["observed_count"] == 1
    assert summary["friendly"]["hidden_count"] == 1
    assert summary["friendly"]["avg_predicted_rating"] == 7.6
    assert summary["friendly"]["imputed_predicted_rating"] == 6.3
    assert "萨摩" in summary["briefing_zh"]
    assert "岛风" in summary["briefing_zh"]
    assert "缅因" in summary["briefing_zh"]


@pytest.mark.asyncio
async def test_radar_ingest_and_postgame_diff_end_to_end(tmp_path: Path) -> None:
    assert normalize_match_bucket("pvp") == ("pvp", None)
    assert normalize_match_bucket("ranked") == ("rank_solo", "rank_solo")
    assert normalize_match_bucket("cooperative") == ("pve", "pve")
    assert normalize_match_bucket("clan") == (None, None)

    dbm = DatabaseManager(tmp_path / "radar.db").open()
    repo = Repository(dbm)
    accounts = AccountsRepository(dbm)
    wg = WGApiClient("test_key", rate_per_sec=500.0)
    events = EventBus()
    radar = RadarService(repo, accounts, wg, events)

    try:
        repo.upsert_ships(
            [
                ShipMeta(4178523856, "Satsuma", "萨摩", 11, "Battleship", "japan", False, True, "", "", ""),
                ShipMeta(4178524144, "Maine", "缅因", 11, "Battleship", "usa", False, True, "", "", ""),
            ]
        )
        repo.upsert_pr_expected(
            {
                4178523856: ExpectedShipValues(4178523856, 110000.0, 0.85, 51.0),
                4178524144: ExpectedShipValues(4178524144, 105000.0, 0.82, 50.5),
            }
        )
        owner = accounts.create_email_account(
            email="u@example.com", password_hash="h", display_name="U", is_approved=True, email_verified=True
        )
        started = int(time.time()) - 120
        post_phase = False

        def _ships_handler(req: httpx.Request) -> httpx.Response:
            aid = int(req.url.params["account_id"])
            if aid == 1001:
                b = 41 if post_phase else 40
                w = 27 if post_phase else 26
                d = 5600000 if post_phase else 5400000
                f = 47 if post_phase else 45
                return httpx.Response(
                    200,
                    json={
                        "status": "ok",
                        "data": {
                            "1001": [
                                {
                                    "ship_id": 4178523856,
                                    "pvp": {
                                        "battles": b,
                                        "wins": w,
                                        "survived_battles": 20 + (1 if post_phase else 0),
                                        "damage_dealt": d,
                                        "frags": f,
                                        "xp": 82000 + (2400 if post_phase else 0),
                                        "damage_scouting": 900000 + (25000 if post_phase else 0),
                                        "art_agro": 50000000 + (1800000 if post_phase else 0),
                                        "torpedo_agro": 4000000,
                                        "planes_killed": 120 + (4 if post_phase else 0),
                                    },
                                }
                            ]
                        },
                    },
                )
            return httpx.Response(200, json={"status": "ok", "data": {str(aid): []}})

        with respx.mock:
            respx.get("https://api.worldofwarships.com/wows/account/list/").mock(
                return_value=httpx.Response(
                    200,
                    json={
                        "status": "ok",
                        "data": [
                            {"account_id": 1001, "nickname": "HeroPlayer"},
                            {"account_id": 2002, "nickname": "HiddenEnemy"},
                        ],
                    },
                )
            )
            respx.get("https://api.worldofwarships.com/wows/account/info/").mock(
                side_effect=lambda req: httpx.Response(
                    200,
                    json={
                        "status": "ok",
                        "data": {
                            "1001": {
                                "account_id": 1001,
                                "nickname": "HeroPlayer",
                                "hidden_profile": False,
                                "last_battle_time": started + 100 if post_phase else started - 3600,
                                "statistics": {"pvp": {"battles": 2001 if post_phase else 2000, "wins": 1100}},
                            },
                            "2002": {
                                "account_id": 2002,
                                "nickname": "HiddenEnemy",
                                "hidden_profile": True,
                                "last_battle_time": 0,
                            },
                        },
                    },
                )
            )
            respx.get("https://api.worldofwarships.com/wows/clans/accountinfo/").mock(
                return_value=httpx.Response(
                    200,
                    json={"status": "ok", "data": {"1001": {"clan": {"clan_id": 1, "tag": "SQ8"}}, "2002": None}},
                )
            )
            respx.get("https://api.worldofwarships.com/wows/ships/stats/").mock(side_effect=_ships_handler)

            match = await radar.ingest_live_match(
                owner_account_id=owner.id,
                realm="na",
                map_name="spaces/15_NE_north",
                map_display_name="North",
                match_group="pvp",
                game_logic="Domination",
                started_at=started,
                vehicles=[
                    {"name": "HeroPlayer", "ship_id": 4178523856, "relation": 0},
                    {"name": "HiddenEnemy", "ship_id": 4178524144, "relation": 2},
                    {"name": ":BotShip:", "ship_id": 4178524144, "relation": 2},
                ],
                lang="zh",
            )
            # Wait for stage-2 background task to complete
            if radar._bg_tasks:
                await asyncio.gather(*list(radar._bg_tasks))

            after_s2 = accounts.get_live_match_for_owner(match["id"], owner.id)
            assert after_s2 is not None
            assert after_s2["status"] == "post_pending"
            hero = next(p for p in after_s2["players"] if p["nickname"] == "HeroPlayer")
            assert hero["predicted_rating"] is not None
            assert hero["ship_name_zh"] == "萨摩"
            assert "self" in hero["highlight_tags"]

            # Now simulate battle finishing on WG API and run post-game poll
            post_phase = True
            done = await radar.process_postgame_poll(match["id"], attempt=0, lang="zh")
            assert done is True

            final = accounts.get_live_match_for_owner(match["id"], owner.id)
            assert final is not None
            assert final["status"] == "completed"
            assert final["outcome"] == "win"
            assert final["coverage"]["exact_count"] == 1
            assert final["coverage"]["hidden_count"] == 1
            hero_final = next(p for p in final["players"] if p["nickname"] == "HeroPlayer")
            assert hero_final["post_status"] == "exact"
            assert hero_final["actual_damage"] == 200000
            assert hero_final["actual_frags"] == 2
            assert hero_final["actual_rating"] is not None and hero_final["actual_rating"] >= 7.5
            assert "mvp" in hero_final["highlight_tags"]

            # Client serializer must NEVER leak pre_ship_snapshot
            serialized = serialize_match_for_client(final)
            assert all("pre_ship_snapshot" not in p for p in serialized["players"])

            # force_refresh=True updates in-place with same match UUID (no UNIQUE collision)
            refreshed = await radar.ingest_live_match(
                owner_account_id=owner.id,
                realm="na",
                map_name="spaces/15_NE_north",
                map_display_name="North",
                match_group="pvp",
                game_logic="Domination",
                started_at=started,
                vehicles=[
                    {"name": "HeroPlayer", "ship_id": 4178523856, "relation": 0},
                    {"name": "HiddenEnemy", "ship_id": 4178524144, "relation": 2},
                    {"name": ":BotShip:", "ship_id": 4178524144, "relation": 2},
                ],
                lang="zh",
                force_refresh=True,
                skip_postgame=True,
            )
            if radar._bg_tasks:
                await asyncio.gather(*list(radar._bg_tasks))
            assert refreshed["id"] == match["id"]

            # Cross-owner isolation: second user ingesting identical arena gets an independent match row
            owner2 = accounts.create_email_account(
                email="u2@example.com", password_hash="h", display_name="U2", is_approved=True, email_verified=True
            )
            match2 = await radar.ingest_live_match(
                owner_account_id=owner2.id,
                realm="na",
                map_name="spaces/15_NE_north",
                map_display_name="North",
                match_group="pvp",
                game_logic="Domination",
                started_at=started,
                vehicles=[
                    {"name": "HeroPlayer", "ship_id": 4178523856, "relation": 0},
                    {"name": "HiddenEnemy", "ship_id": 4178524144, "relation": 2},
                ],
                lang="zh",
                skip_postgame=True,
            )
            if radar._bg_tasks:
                await asyncio.gather(*list(radar._bg_tasks))
            assert match2["id"] != match["id"]
            assert accounts.get_live_match_for_owner(match["id"], owner2.id) is None
    finally:
        await wg.aclose()
        dbm.close()


def test_upsert_ships_preserve_existing_zh_protects_uncensored_names(tmp_path: Path) -> None:
    dbm = DatabaseManager(tmp_path / "ships.db").open()
    try:
        repo = Repository(dbm)
        repo.upsert_ships(
            [ShipMeta(4178523856, "Satsuma", "萨摩", 11, "Battleship", "japan", False, True, "", "", "")]
        )
        # Simulate Vortex outage where WG Developer API returned censored '鹏'
        repo.upsert_ships(
            [ShipMeta(4178523856, "Satsuma", "鹏", 11, "Battleship", "japan", False, True, "", "", "")],
            preserve_existing_zh=True,
        )
        meta = repo.get_ships_map([4178523856])[4178523856]
        assert meta.name_zh == "萨摩"
    finally:
        dbm.close()


@pytest.mark.asyncio
async def test_yuyuko_v3_global_ship_rank_parser() -> None:
    from wows_bot.clients.yuyuko_rank import YuyukoRankClient

    client = YuyukoRankClient("https://v3-api.wows.shinoaki.com", enabled=True)
    try:
        with respx.mock:
            respx.get("https://v3-api.wows.shinoaki.com/public/rank/yuyuko_ship/na").mock(
                return_value=httpx.Response(
                    200,
                    json={
                        "code": 200,
                        "message": "success",
                        "data": {
                            "value": [
                                {
                                    "userInfo": {
                                        "server": "na",
                                        "clanInfo": {"tag": "KTR"},
                                        "accountId": 1032214485,
                                        "userName": "Apex_captainCaesar",
                                    },
                                    "accountId": 1032214485,
                                    "battle": 150,
                                    "damage": 210473,
                                    "frags": 1.89,
                                    "wins": 78.0,
                                    "xp": 1859,
                                    "pr": {"code": 8, "value": 2902, "name": "神佬水平"},
                                    "shipId": 4178523856,
                                }
                            ]
                        },
                    },
                )
            )
            entries = await client.fetch_ship_rank("na", 4178523856)
            assert entries is not None
            assert len(entries) == 1
            assert entries[0] == {
                "account_id": 1032214485,
                "nickname": "Apex_captainCaesar",
                "clan_tag": "KTR",
                "battles": 150,
                "win_rate": 78.0,
                "avg_damage": 210473.0,
                "avg_frags": 1.89,
                "avg_xp": 1859.0,
                "pr": 2902,
            }
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_radar_postgame_survives_client_timezone_skew(tmp_path: Path) -> None:
    """A 5-hour-skewed client started_at (e.g. UTC-5 local time sent as UTC) must NOT expire deadline_at early."""
    dbm = DatabaseManager(tmp_path / "skew.db").open()
    repo = Repository(dbm)
    accounts = AccountsRepository(dbm)
    wg = WGApiClient("test_key", rate_per_sec=500.0)
    events = EventBus()
    radar = RadarService(repo, accounts, wg, events)
    try:
        repo.upsert_ships(
            [ShipMeta(4178523856, "Satsuma", "萨摩", 11, "Battleship", "japan", False, True, "", "", "")]
        )
        owner = accounts.create_email_account(
            email="skew@example.com", password_hash="h", display_name="Skew", is_approved=True, email_verified=True
        )
        now = int(time.time())
        skewed_started_at = now - 5 * 3600  # 5 hours in the past (EST parsed as UTC)
        with respx.mock:
            respx.get("https://api.worldofwarships.com/wows/account/list/").mock(
                return_value=httpx.Response(
                    200,
                    json={"status": "ok", "data": [{"account_id": 1001, "nickname": "SkewPlayer"}]},
                )
            )
            respx.get("https://api.worldofwarships.com/wows/account/info/").mock(
                return_value=httpx.Response(
                    200,
                    json={
                        "status": "ok",
                        "data": {
                            "1001": {
                                "account_id": 1001,
                                "nickname": "SkewPlayer",
                                "hidden_profile": False,
                                "last_battle_time": now - 600,
                                "statistics": {"pvp": {"battles": 100, "wins": 55}},
                            }
                        },
                    },
                )
            )
            respx.get("https://api.worldofwarships.com/wows/clans/accountinfo/").mock(
                return_value=httpx.Response(200, json={"status": "ok", "data": {"1001": None}})
            )
            respx.get("https://api.worldofwarships.com/wows/ships/stats/").mock(
                return_value=httpx.Response(
                    200,
                    json={
                        "status": "ok",
                        "data": {
                            "1001": [
                                {
                                    "ship_id": 4178523856,
                                    "pvp": {
                                        "battles": 10,
                                        "wins": 6,
                                        "survived_battles": 5,
                                        "damage_dealt": 1200000,
                                        "frags": 12,
                                        "xp": 18000,
                                        "damage_scouting": 100000,
                                        "art_agro": 5000000,
                                        "torpedo_agro": 500000,
                                        "planes_killed": 10,
                                        "main_battery": {"hits": 300, "shots": 1000},
                                    },
                                }
                            ]
                        },
                    },
                )
            )
            match = await radar.ingest_live_match(
                owner_account_id=owner.id,
                realm="na",
                map_name="spaces/58_RidgeNew",
                map_display_name="58_RidgeNew",
                match_group="pvp",
                game_logic="Domination",
                started_at=skewed_started_at,
                vehicles=[{"name": "SkewPlayer", "ship_id": 4178523856, "relation": 0}],
            )
            if radar._bg_tasks:
                await asyncio.gather(*list(radar._bg_tasks))

            stored = accounts.get_live_match_internal(match["id"])
            assert stored is not None
            assert stored["deadline_at"] is not None
            assert stored["deadline_at"] > now + 1500
            assert abs(stored["started_at"] - now) < 60

            # First poll while match is still running must stay post_pending (NOT immediately partial/unresolved!)
            done = await radar.process_postgame_poll(match["id"], attempt=0)
            assert done is False
            still_pending = accounts.get_live_match_internal(match["id"])
            assert still_pending is not None
            assert still_pending["status"] == "post_pending"
            assert still_pending["players"][0]["post_status"] == "pending"

            # Manual rescue: if a recent match became partial/unresolved, trigger_postgame_check reopens it!
            still_pending["status"] = "partial"
            still_pending["players"][0]["post_status"] = "unresolved"
            still_pending["deadline_at"] = now - 60
            accounts.save_live_match(still_pending)
            assert radar.trigger_postgame_check(match["id"], owner.id) is True
            reopened = accounts.get_live_match_internal(match["id"])
            assert reopened is not None
            assert reopened["status"] == "post_pending"
            assert reopened["players"][0]["post_status"] == "pending"
            assert reopened["deadline_at"] is not None and reopened["deadline_at"] > now
    finally:
        await wg.aclose()
        dbm.close()
