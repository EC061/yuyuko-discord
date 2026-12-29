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
    assert summary["friendly"]["imputed_predicted_rating"] == 6.15  # hidden profiles count as 4.7
    assert "萨摩" in summary["briefing_zh"]
    assert "岛风" in summary["briefing_zh"]
    assert "缅因" in summary["briefing_zh"]


@pytest.mark.asyncio
@pytest.mark.parametrize("account_battle_delta", [1, 2])
async def test_radar_ingest_and_postgame_diff_end_to_end(
    tmp_path: Path, account_battle_delta: int
) -> None:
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
                                "statistics": {"pvp": {"battles": 2000 + account_battle_delta if post_phase else 2000, "wins": 1100}},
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
            assert hero["expected_source"] == "wows_numbers_exact"
            assert hero["account_ship_norm_pr"] == hero["account_pr"]
            assert hero["ship_name_zh"] == "萨摩"
            assert "self" in hero["highlight_tags"]

            # Now simulate battle finishing on WG API and run post-game poll
            post_phase = True
            done = await radar.process_postgame_poll(match["id"], attempt=0, lang="zh")
            assert done is True

            final = accounts.get_live_match_for_owner(match["id"], owner.id)
            assert final is not None
            assert final["status"] == "completed"
            exact = account_battle_delta == 1
            assert final["outcome"] == ("win" if exact else "unknown")
            assert final["rating_model_version"] == "v2"
            assert final["coverage"]["exact_count"] == int(exact)
            assert final["coverage"]["diluted_count"] == int(not exact)
            assert final["coverage"]["hidden_count"] == 1
            hero_final = next(p for p in final["players"] if p["nickname"] == "HeroPlayer")
            assert hero_final["post_status"] == ("exact" if exact else "diluted")
            assert hero_final["signal_tier"] == ("api_exact" if exact else "api_diluted")
            assert hero_final["actual_base_xp"] is None
            assert hero_final["actual_raw_xp"] is None
            assert hero_final["actual_pr"] == hero_final["actual_classic_pr"] > 0
            assert hero_final["actual_impact_pr"] > 0
            assert hero_final["actual_breakdown"]["factors"]
            assert hero_final["actual_damage"] == 200000
            assert hero_final["actual_frags"] == 2
            assert hero_final["actual_rating"] is not None and hero_final["actual_rating"] >= 7.5
            assert ("mvp" in hero_final["highlight_tags"]) == exact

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

            # One player's result while others are still pending already freezes the battle: a forced refresh
            # would replace the forecast with stats that include this very battle.
            partial = accounts.get_live_match_internal(match["id"])
            partial.update(status="post_pending", outcome="unknown", coverage={})
            forecast = {"model_version": "we1", "win_probability": 0.41, "preliminary": False}
            partial["summary"]["win_estimate"] = forecast
            for p in partial["players"]:
                p.pop("post_source", None)
            partial["players"][0].update(post_source="wg_api", post_status="exact", strength=0.1234)
            accounts.save_live_match(partial)
            kept = await radar.ingest_live_match(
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
            assert kept["summary"]["win_estimate"] == forecast
            assert kept["players"][0]["strength"] == 0.1234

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


@pytest.mark.asyncio
async def test_postgame_outcome_requires_quorum_and_uses_majority_vote(tmp_path: Path) -> None:
    """One lagged opponent finishing a previous battle mid-match must NOT declare loss;
    and once the real lobby finishes, majority vote must override the single stale outlier."""
    dbm = DatabaseManager(tmp_path / "quorum.db").open()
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
            email="q@example.com", password_hash="h", display_name="Q", is_approved=True, email_verified=True
        )
        now = int(time.time())
        pre_snap = {
            "battles": 10,
            "wins": 5,
            "survived_battles": 5,
            "damage_dealt": 1000000,
            "frags": 10,
            "xp": 15000,
            "damage_scouting": 100000,
            "art_agro": 5000000,
            "torpedo_agro": 500000,
            "planes_killed": 5,
            "main_hits": 200,
            "main_shots": 600,
        }

        def _make_player(aid: int, name: str, team: str, is_self: bool = False) -> dict:
            return {
                "team": team,
                "relation": 0 if is_self else (1 if team == "friendly" else 2),
                "is_self": is_self,
                "is_bot": False,
                "is_guildmate": False,
                "account_id": aid,
                "nickname": name,
                "clan_tag": "",
                "ship_id": 4178523856,
                "ship_name_zh": "萨摩",
                "ship_name_en": "Satsuma",
                "ship_tier": 11,
                "ship_type": "Battleship",
                "ship_icon": "",
                "hidden_profile": False,
                "last_battle_time": now - 600,
                "last_battle_days": 0,
                "account_battles": 100,
                "account_wr": 52.0,
                "account_pr": 1500,
                "weighted_wr": 52.0,
                "ship_battles": 10,
                "ship_wr": 50.0,
                "ship_avg_damage": 100000,
                "ship_pr": 1500,
                "predicted_rating": 5.5,
                "predicted_tier": "above_average",
                "predicted_color": "#22c55e",
                "predicted_confidence": "high",
                "predicted_breakdown": {},
                "pre_ship_snapshot": dict(pre_snap),
                "pre_account_battles": 100,
                "post_status": "pending",
                "actual_battles_delta": 0,
                "actual_damage": None,
                "actual_frags": None,
                "actual_xp": None,
                "actual_spotting": None,
                "actual_potential": None,
                "actual_planes": None,
                "actual_survived": None,
                "actual_win": None,
                "actual_pr": None,
                "actual_rating": None,
                "actual_tier": None,
                "actual_color": None,
                "rating_delta": None,
                "performance_tag": None,
                "highlight_tags": ["self"] if is_self else [],
            }

        players = [
            _make_player(101, "SelfPlayer", "friendly", is_self=True),
            _make_player(102, "Ally2", "friendly"),
            _make_player(103, "Ally3", "friendly"),
            _make_player(201, "LaggedEnemy", "enemy"),
            _make_player(202, "Enemy2", "enemy"),
            _make_player(203, "Enemy3", "enemy"),
        ]
        match_id = "quorum_match_1"
        accounts.save_live_match(
            {
                "id": match_id,
                "owner_account_id": owner.id,
                "ingest_idempotency_key": "idem_q1",
                "correlation_key": "corr_q1",
                "realm": "na",
                "map_name": "spaces/54_Faroe",
                "map_display_name": "54_Faroe",
                "match_group": "pvp",
                "game_logic": "Domination",
                "started_at": now - 60,
                "ended_at": None,
                "deadline_at": now + 1800,
                "status": "post_pending",
                "outcome": "unknown",
                "rating_model_version": "v1",
                "coverage": {"total_humans": 6, "exact_count": 0, "pending_count": 6},
                "summary": {},
                "players": players,
                "created_at": now - 60,
                "updated_at": now - 60,
            }
        )

        # Phase 1: ONLY LaggedEnemy (201) ticks +1 battle / +1 win while the other 5 are still in battle!
        with respx.mock:
            respx.get("https://api.worldofwarships.com/wows/account/info/").mock(
                return_value=httpx.Response(
                    200,
                    json={
                        "status": "ok",
                        "data": {
                            str(aid): {
                                "account_id": aid,
                                "hidden_profile": False,
                                "last_battle_time": (now + 10) if aid == 201 else (now - 600),
                                "statistics": {"pvp": {"battles": 101 if aid == 201 else 100}},
                            }
                            for aid in (101, 102, 103, 201, 202, 203)
                        },
                    },
                )
            )
            respx.get("https://api.worldofwarships.com/wows/ships/stats/").mock(
                return_value=httpx.Response(
                    200,
                    json={
                        "status": "ok",
                        "data": {
                            "201": [
                                {
                                    "ship_id": 4178523856,
                                    "pvp": {
                                        **pre_snap,
                                        "battles": 11,
                                        "wins": 6,  # Won their PREVIOUS lagged battle!
                                        "damage_dealt": 1050000,
                                        "main_battery": {"hits": 210, "shots": 630},
                                    },
                                }
                            ]
                        },
                    },
                )
            )
            done1 = await radar.process_postgame_poll(match_id, attempt=0)
            assert done1 is False
            mid = accounts.get_live_match_internal(match_id)
            assert mid is not None
            # Must stay "unknown", NEVER "loss" from 1 stray lagged opponent!
            assert mid["outcome"] == "unknown"
            assert mid["status"] == "post_pending"

        # Phase 2: Real battle finishes — all 3 friendlies WIN and the remaining 2 enemies LOSE!
        with respx.mock:
            respx.get("https://api.worldofwarships.com/wows/account/info/").mock(
                return_value=httpx.Response(
                    200,
                    json={
                        "status": "ok",
                        "data": {
                            str(aid): {
                                "account_id": aid,
                                "hidden_profile": False,
                                "last_battle_time": now + 60,
                                "statistics": {"pvp": {"battles": 101}},
                            }
                            for aid in (101, 102, 103, 202, 203)
                        },
                    },
                )
            )

            def _ship_resp(request: httpx.Request) -> httpx.Response:
                aid = int(request.url.params["account_id"])
                won = aid in (101, 102, 103)
                return httpx.Response(
                    200,
                    json={
                        "status": "ok",
                        "data": {
                            str(aid): [
                                {
                                    "ship_id": 4178523856,
                                    "pvp": {
                                        **pre_snap,
                                        "battles": 11,
                                        "wins": 6 if won else 5,
                                        "damage_dealt": 1120000,
                                        "main_battery": {"hits": 220, "shots": 640},
                                    },
                                }
                            ]
                        },
                    },
                )

            respx.get("https://api.worldofwarships.com/wows/ships/stats/").mock(side_effect=_ship_resp)
            done2 = await radar.process_postgame_poll(match_id, attempt=1)
            assert done2 is True
            final = accounts.get_live_match_internal(match_id)
            assert final is not None
            # 5 win votes vs 1 stale loss vote -> majority resolves cleanly to "win"!
            assert final["status"] == "completed"
            assert final["outcome"] == "win"
    finally:
        await wg.aclose()
        dbm.close()


@pytest.mark.asyncio
async def test_partial_rescue_never_strands_rejects_later_battles_and_guards_draw_votes(tmp_path: Path) -> None:
    """Verify:
    1) Rescuing a recent partial match preserves ended_at, schedules recurring (single_shot=False) poll,
       rejects later battles beyond +30m attribution window, and closes back to partial when unresolved.
    2) status='live' rejects trigger_postgame_check & process_postgame_poll.
    3) Three enemy actual_win=False votes with 0 friendly wins never falsely declare a friendly WIN (draw safety).
    """
    dbm = DatabaseManager(tmp_path / "rescue_guard.db").open()
    repo = Repository(dbm)
    accounts = AccountsRepository(dbm)
    events = EventBus()
    wg = WGApiClient("test_key", rate_per_sec=500.0)
    radar = RadarService(repo, accounts, wg, events)
    try:
        repo.upsert_ships([ShipMeta(4178523856, "Satsuma", "萨摩", 11, "Battleship", "japan", False, False, "", "", "")])
        repo.upsert_pr_expected({4178523856: ExpectedShipValues(4178523856, 130000.0, 1.0, 52.0)})
        user = accounts.create_email_account(
            email="rescue@test.local", password_hash="pw", display_name="Rescuer", is_approved=True, email_verified=True
        )

        now = int(time.time())
        started_at = now - 3600
        orig_ended = started_at + 900
        pre_snap = {
            "battles": 10,
            "wins": 5,
            "survived_battles": 5,
            "damage_dealt": 1_000_000,
            "frags": 10,
            "xp": 15000,
            "damage_scouting": 200000,
            "art_agro": 5_000_000,
            "torpedo_agro": 500_000,
            "planes_killed": 5,
        }

        def _p(aid: int, team: str, post_status: str, win: bool | None = None) -> dict:
            return {
                "team": team,
                "relation": 0 if aid == 101 else (1 if team == "friendly" else 2),
                "is_self": aid == 101,
                "is_bot": False,
                "is_guildmate": False,
                "account_id": aid,
                "nickname": f"P{aid}",
                "clan_tag": "",
                "ship_id": 4178523856,
                "ship_name_zh": "萨摩",
                "ship_name_en": "Satsuma",
                "ship_tier": 11,
                "ship_type": "Battleship",
                "ship_icon": "",
                "hidden_profile": False,
                "last_battle_time": started_at - 600,
                "last_battle_days": 0,
                "account_battles": 100,
                "account_wr": 52.0,
                "account_pr": 1500,
                "weighted_wr": 52.0,
                "ship_battles": 10,
                "ship_wr": 50.0,
                "ship_avg_damage": 100000,
                "ship_pr": 1500,
                "predicted_rating": 5.5,
                "predicted_tier": "good",
                "predicted_color": "#42a800",
                "predicted_confidence": "medium",
                "predicted_breakdown": {},
                "pre_account_battles": 100,
                "pre_ship_snapshot": dict(pre_snap),
                "post_status": post_status,
                "actual_battles_delta": 1 if post_status == "exact" else 0,
                "actual_damage": 100000 if post_status == "exact" else None,
                "actual_frags": 1 if post_status == "exact" else None,
                "actual_xp": None,
                "actual_spotting": None,
                "actual_potential": None,
                "actual_planes": None,
                "actual_survived": None,
                "actual_win": win,
                "actual_pr": None,
                "actual_rating": 5.5 if post_status == "exact" else None,
                "actual_tier": None,
                "actual_color": None,
                "rating_delta": None,
                "performance_tag": None,
                "highlight_tags": [],
            }

        live_id = "match_live_guard"
        accounts.save_live_match(
            {
                "id": live_id,
                "owner_account_id": user.id,
                "ingest_idempotency_key": "idem_live",
                "correlation_key": "corr_live",
                "realm": "na",
                "map_name": "spaces/54_Faroe",
                "map_display_name": "54_Faroe",
                "match_group": "pvp",
                "game_logic": "Domination",
                "started_at": now,
                "ended_at": None,
                "deadline_at": now + 1800,
                "status": "live",
                "outcome": "unknown",
                "rating_model_version": "v1",
                "coverage": {},
                "summary": {},
                "players": [_p(101, "friendly", "pending")],
            }
        )
        assert radar.trigger_postgame_check(live_id, user.id) is False
        assert await radar.process_postgame_poll(live_id) is False
        assert accounts.get_live_match_internal(live_id)["status"] == "live"  # type: ignore[index]

        rescue_id = "match_rescue_draw"
        accounts.save_live_match(
            {
                "id": rescue_id,
                "owner_account_id": user.id,
                "ingest_idempotency_key": "idem_rescue",
                "correlation_key": "corr_rescue",
                "realm": "na",
                "map_name": "spaces/54_Faroe",
                "map_display_name": "54_Faroe",
                "match_group": "pvp",
                "game_logic": "Domination",
                "started_at": started_at,
                "ended_at": orig_ended,
                "deadline_at": started_at + 1800,
                "status": "partial",
                "outcome": "unknown",
                "rating_model_version": "v1",
                "coverage": {},
                "summary": {},
                "players": [
                    _p(101, "friendly", "unresolved"),
                    _p(201, "enemy", "exact", win=False),
                    _p(202, "enemy", "exact", win=False),
                    _p(203, "enemy", "exact", win=False),
                ],
            }
        )

        assert radar.trigger_postgame_check(rescue_id, user.id) is True
        reopened = accounts.get_live_match_internal(rescue_id)
        assert reopened is not None
        assert reopened["status"] == "post_pending"
        assert reopened["ended_at"] == orig_ended

        # Simulate WG returning a battle from 50 minutes after started_at (> +30m upper bound)
        with respx.mock:
            respx.get("https://api.worldofwarships.com/wows/account/info/").mock(
                return_value=httpx.Response(
                    200,
                    json={
                        "status": "ok",
                        "data": {
                            "101": {
                                "account_id": 101,
                                "hidden_profile": False,
                                "last_battle_time": started_at + 3000,
                                "statistics": {"pvp": {"battles": 101}},
                            }
                        },
                    },
                )
            )
            done = await radar.process_postgame_poll(rescue_id, attempt=1, single_shot=False)
            assert done is True
            after = accounts.get_live_match_internal(rescue_id)
            assert after is not None
            ally = next(p for p in after["players"] if p["account_id"] == 101)
            assert ally["post_status"] == "unresolved"
            # 3 enemy False votes with 0 friendly wins -> MUST stay unknown (draw-safe, never false WIN)!
            assert after["outcome"] == "unknown"
            assert after["status"] == "partial"
    finally:
        await wg.aclose()
        dbm.close()


def _make_ship_payload(ship_id: int, *, battles: int = 40) -> list[dict[str, object]]:
    return [
        {
            "ship_id": ship_id,
            "pvp": {
                "battles": battles,
                "wins": int(battles * 0.6),
                "survived_battles": int(battles * 0.5),
                "damage_dealt": battles * 135_000,
                "frags": int(battles * 1.2),
                "xp": battles * 2000,
                "damage_scouting": battles * 22_000,
                "art_agro": battles * 1_250_000,
                "torpedo_agro": battles * 100_000,
                "planes_killed": battles * 3,
            },
        }
    ]


def _seed_retry_env(tmp_path: Path, name: str):
    dbm = DatabaseManager(tmp_path / f"{name}.db").open()
    repo = Repository(dbm)
    accounts = AccountsRepository(dbm)
    wg = WGApiClient("test_key", rate_per_sec=500.0)
    events = EventBus()
    radar = RadarService(repo, accounts, wg, events)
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
        email=f"{name}@example.com", password_hash="h", display_name="U", is_approved=True, email_verified=True
    )
    return dbm, repo, accounts, wg, events, radar, owner


@pytest.mark.asyncio
async def test_radar_stage2_retries_twice_then_succeeds_and_enqueues_postgame_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from unittest.mock import MagicMock

    from wows_bot.clients.wg_api import WGApiError
    from wows_bot.services import radar as radar_mod

    dbm, repo, accounts, wg, events, radar, owner = _seed_retry_env(tmp_path, "retry_twice")
    sleep_calls: list[float] = []

    async def _fast_sleep(seconds: float) -> None:
        sleep_calls.append(seconds)
        await asyncio.sleep(0)

    monkeypatch.setattr(radar, "_sleep", _fast_sleep)
    monkeypatch.setattr(radar_mod.random, "uniform", lambda _a, _b: 1.0)

    enqueued: list[dict[str, object]] = []
    fake_queue = MagicMock()
    fake_queue.enqueue.side_effect = lambda payload, delay=0.0: enqueued.append(payload)
    dbm.postgame_queue = fake_queue

    pop_sample_calls: list[list[dict[str, float | int]]] = []
    orig_record = accounts.record_ship_population_samples

    def _spy_record(samples: list[dict[str, float | int]]) -> None:
        pop_sample_calls.append(list(samples))
        orig_record(samples)

    monkeypatch.setattr(accounts, "record_ship_population_samples", _spy_record)

    attempts = 0
    retry_gate = asyncio.Event()
    first_pass_done = asyncio.Event()

    async def _fake_ships_stats(realm: str, account_id: int, **_kwargs: object) -> list[dict[str, object]]:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise WGApiError("WG API error (504) on na:/ships/stats/: SOURCE_NOT_AVAILABLE")
        await retry_gate.wait()
        if attempts == 2:
            raise WGApiError("WG API error (504) on na:/ships/stats/: SOURCE_NOT_AVAILABLE")
        return _make_ship_payload(4178523856, battles=40)

    monkeypatch.setattr(wg, "get_account_ships_stats", _fake_ships_stats)
    started = int(time.time()) - 60

    try:
        async with events.subscribe(owner.id) as sub:
            with respx.mock:
                respx.get("https://api.worldofwarships.com/wows/account/list/").mock(
                    return_value=httpx.Response(
                        200,
                        json={"status": "ok", "data": [{"account_id": 1001, "nickname": "FlakyPlayer"}]},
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
                                    "nickname": "FlakyPlayer",
                                    "hidden_profile": False,
                                    "last_battle_time": started - 3600,
                                    "statistics": {"pvp": {"battles": 2000, "wins": 1100}},
                                }
                            },
                        },
                    )
                )
                respx.get("https://api.worldofwarships.com/wows/clans/accountinfo/").mock(
                    return_value=httpx.Response(200, json={"status": "ok", "data": {"1001": None}})
                )

                match = await radar.ingest_live_match(
                    owner_account_id=owner.id,
                    realm="na",
                    map_name="spaces/15_NE_north",
                    map_display_name="North",
                    match_group="pvp",
                    game_logic="Domination",
                    started_at=started,
                    vehicles=[{"name": "FlakyPlayer", "ship_id": 4178523856, "relation": 0}],
                    lang="zh",
                )

            # Wait until first pass publishes radar.completed; ingest lock must already be released
            collected: list[dict[str, object]] = []
            while True:
                ev = await asyncio.wait_for(sub.get(), timeout=2.0)
                collected.append(ev)
                if ev["type"] == "radar.completed":
                    first_pass_done.set()
                    break

            assert first_pass_done.is_set()
            # Give the event loop a tick for _run_stage2's finally block
            await asyncio.sleep(0)
            assert owner.id not in radar._active_user_ingests
            assert len(enqueued) == 1

            # Now let retries proceed
            retry_gate.set()
            while radar._bg_tasks:
                await asyncio.gather(*list(radar._bg_tasks))

            while not sub.empty():
                collected.append(sub.get_nowait())

        resolved_events = [e["player"] for e in collected if e["type"] == "radar.player_resolved"]
        completed_events = [e["match"] for e in collected if e["type"] == "radar.completed"]

        # Two retrying events (after 1st pass fail + 1st retry fail), then one "ok" event
        assert [p["stats_status"] for p in resolved_events] == ["retrying", "retrying", "ok"]
        assert isinstance(resolved_events[0]["stats_retry_at"], int)
        assert isinstance(resolved_events[1]["stats_retry_at"], int)
        assert resolved_events[2]["stats_retry_at"] is None
        assert resolved_events[2]["ship_battles"] == 40
        assert resolved_events[2]["predicted_rating"] is not None

        # radar.completed published twice (first pass + final recovery merge); postgame enqueued once
        assert len(completed_events) == 2
        assert completed_events[0]["players"][0]["stats_status"] == "retrying"
        assert completed_events[1]["players"][0]["stats_status"] == "ok"
        assert len(enqueued) == 1

        # Exponential backoff sleeps: 2s, 4s
        assert sleep_calls == [2.0, 4.0]

        # Persisted in DB and pop sample recorded exactly once
        saved = accounts.get_live_match_for_owner(match["id"], owner.id)
        assert saved is not None
        p = saved["players"][0]
        assert p["stats_status"] == "ok"
        assert p["stats_retry_at"] is None
        assert p["ship_battles"] == 40
        assert p["account_pr"] > 0
        assert sum(len(batch) for batch in pop_sample_calls) == 1
    finally:
        await wg.aclose()
        dbm.close()


@pytest.mark.asyncio
async def test_radar_stage2_independent_player_retries_do_not_block_each_other(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from wows_bot.clients.wg_api import WGApiError
    from wows_bot.services import radar as radar_mod

    dbm, repo, accounts, wg, events, radar, owner = _seed_retry_env(tmp_path, "retry_indep")

    async def _fast_sleep(_seconds: float) -> None:
        await asyncio.sleep(0)

    monkeypatch.setattr(radar, "_sleep", _fast_sleep)
    monkeypatch.setattr(radar_mod.random, "uniform", lambda _a, _b: 1.0)

    calls_by_aid: dict[int, int] = {1001: 0, 2002: 0}
    release_slow_player = asyncio.Event()

    async def _fake_ships_stats(realm: str, account_id: int, **_kwargs: object) -> list[dict[str, object]]:
        calls_by_aid[account_id] += 1
        if calls_by_aid[account_id] == 1:
            raise WGApiError("WG API error (504) on na:/ships/stats/: SOURCE_NOT_AVAILABLE")
        if account_id == 1001:
            return _make_ship_payload(4178523856, battles=55)
        await release_slow_player.wait()
        return _make_ship_payload(4178524144, battles=30)

    monkeypatch.setattr(wg, "get_account_ships_stats", _fake_ships_stats)
    started = int(time.time()) - 60

    try:
        async with events.subscribe(owner.id) as sub:
            with respx.mock:
                respx.get("https://api.worldofwarships.com/wows/account/list/").mock(
                    return_value=httpx.Response(
                        200,
                        json={
                            "status": "ok",
                            "data": [
                                {"account_id": 1001, "nickname": "FastRecover"},
                                {"account_id": 2002, "nickname": "SlowRecover"},
                            ],
                        },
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
                                    "nickname": "FastRecover",
                                    "hidden_profile": False,
                                    "last_battle_time": started - 3600,
                                    "statistics": {"pvp": {"battles": 1800, "wins": 1000}},
                                },
                                "2002": {
                                    "account_id": 2002,
                                    "nickname": "SlowRecover",
                                    "hidden_profile": False,
                                    "last_battle_time": started - 3600,
                                    "statistics": {"pvp": {"battles": 1500, "wins": 750}},
                                },
                            },
                        },
                    )
                )
                respx.get("https://api.worldofwarships.com/wows/clans/accountinfo/").mock(
                    return_value=httpx.Response(
                        200, json={"status": "ok", "data": {"1001": None, "2002": None}}
                    )
                )

                match = await radar.ingest_live_match(
                    owner_account_id=owner.id,
                    realm="na",
                    map_name="spaces/15_NE_north",
                    map_display_name="North",
                    match_group="pvp",
                    game_logic="Domination",
                    started_at=started,
                    vehicles=[
                        {"name": "FastRecover", "ship_id": 4178523856, "relation": 0},
                        {"name": "SlowRecover", "ship_id": 4178524144, "relation": 2},
                    ],
                    lang="zh",
                )

            # FastRecover must resolve to "ok" BEFORE SlowRecover is even unblocked
            saw_fast_ok = False
            while not saw_fast_ok:
                ev = await asyncio.wait_for(sub.get(), timeout=2.0)
                if (
                    ev["type"] == "radar.player_resolved"
                    and ev["player"]["nickname"] == "FastRecover"
                    and ev["player"]["stats_status"] == "ok"
                ):
                    saw_fast_ok = True

            assert not release_slow_player.is_set()
            assert calls_by_aid[1001] == 2

            # Now unblock SlowRecover and wait for all retry + debounce tasks to finish
            release_slow_player.set()
            while radar._bg_tasks:
                await asyncio.gather(*list(radar._bg_tasks))

        saved = accounts.get_live_match_for_owner(match["id"], owner.id)
        assert saved is not None
        by_name = {p["nickname"]: p for p in saved["players"]}
        assert by_name["FastRecover"]["stats_status"] == "ok"
        assert by_name["FastRecover"]["ship_battles"] == 55
        assert by_name["SlowRecover"]["stats_status"] == "ok"
        assert by_name["SlowRecover"]["ship_battles"] == 30
    finally:
        await wg.aclose()
        dbm.close()


@pytest.mark.asyncio
async def test_radar_stage2_retry_exhausted_marks_unavailable_and_stops_on_terminal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from wows_bot.clients.wg_api import WGApiError
    from wows_bot.services import radar as radar_mod

    dbm, repo, accounts, wg, events, radar, owner = _seed_retry_env(tmp_path, "retry_unavail")
    sleep_calls: list[float] = []

    async def _fast_sleep(seconds: float) -> None:
        sleep_calls.append(seconds)
        await asyncio.sleep(0)

    monkeypatch.setattr(radar, "_sleep", _fast_sleep)
    monkeypatch.setattr(radar_mod.random, "uniform", lambda _a, _b: 1.0)

    async def _always_504(_realm: str, _aid: int, **_kwargs: object) -> list[dict[str, object]]:
        raise WGApiError("WG API error (504) on na:/ships/stats/: SOURCE_NOT_AVAILABLE")

    monkeypatch.setattr(wg, "get_account_ships_stats", _always_504)
    started = int(time.time()) - 60

    try:
        async with events.subscribe(owner.id) as sub:
            with respx.mock:
                respx.get("https://api.worldofwarships.com/wows/account/list/").mock(
                    return_value=httpx.Response(
                        200,
                        json={"status": "ok", "data": [{"account_id": 1001, "nickname": "OutagePlayer"}]},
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
                                    "nickname": "OutagePlayer",
                                    "hidden_profile": False,
                                    "last_battle_time": started - 3600,
                                    "statistics": {"pvp": {"battles": 2000, "wins": 1050}},
                                }
                            },
                        },
                    )
                )
                respx.get("https://api.worldofwarships.com/wows/clans/accountinfo/").mock(
                    return_value=httpx.Response(200, json={"status": "ok", "data": {"1001": None}})
                )

                match = await radar.ingest_live_match(
                    owner_account_id=owner.id,
                    realm="na",
                    map_name="spaces/15_NE_north",
                    map_display_name="North",
                    match_group="pvp",
                    game_logic="Domination",
                    started_at=started,
                    vehicles=[{"name": "OutagePlayer", "ship_id": 4178523856, "relation": 0}],
                    lang="zh",
                )

            while radar._bg_tasks:
                await asyncio.gather(*list(radar._bg_tasks))

            collected: list[dict[str, object]] = []
            while not sub.empty():
                collected.append(sub.get_nowait())

        # Cumulative wait stays <= 210s (~3.5m) with 2, 4, 8, 16, 32, 64, 64s backoff
        assert sleep_calls == [2.0, 4.0, 8.0, 16.0, 32.0, 64.0, 64.0]
        assert sum(sleep_calls) <= radar_mod.STAGE2_RETRY_MAX_CUMULATIVE_SECONDS

        completed_events = [e["match"] for e in collected if e["type"] == "radar.completed"]
        assert len(completed_events) == 2
        assert completed_events[0]["players"][0]["stats_status"] == "retrying"
        assert completed_events[1]["players"][0]["stats_status"] == "unavailable"
        assert completed_events[1]["players"][0]["stats_retry_at"] is None
        assert completed_events[1]["players"][0]["ship_battles"] is None

        saved = accounts.get_live_match_for_owner(match["id"], owner.id)
        assert saved is not None
        assert saved["players"][0]["stats_status"] == "unavailable"
        assert saved["players"][0]["stats_retry_at"] is None
        assert saved["players"][0]["ship_battles"] is None

        # --- Early stop when match becomes "completed" mid-retry ---
        wg_calls = 0
        sleep_gate = asyncio.Event()
        entered_sleep = asyncio.Event()

        async def _gated_sleep(_s: float) -> None:
            entered_sleep.set()
            await sleep_gate.wait()

        async def _counting_504(_realm: str, _aid: int, **_kwargs: object) -> list[dict[str, object]]:
            nonlocal wg_calls
            wg_calls += 1
            raise WGApiError("WG API error (504) on na:/ships/stats/: SOURCE_NOT_AVAILABLE")

        monkeypatch.setattr(radar, "_sleep", _gated_sleep)
        monkeypatch.setattr(wg, "get_account_ships_stats", _counting_504)

        async with events.subscribe(owner.id) as sub2:
            with respx.mock:
                respx.get("https://api.worldofwarships.com/wows/account/list/").mock(
                    return_value=httpx.Response(
                        200,
                        json={"status": "ok", "data": [{"account_id": 1001, "nickname": "OutagePlayer"}]},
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
                                    "nickname": "OutagePlayer",
                                    "hidden_profile": False,
                                    "last_battle_time": started - 3600,
                                    "statistics": {"pvp": {"battles": 2000, "wins": 1050}},
                                }
                            },
                        },
                    )
                )
                respx.get("https://api.worldofwarships.com/wows/clans/accountinfo/").mock(
                    return_value=httpx.Response(200, json={"status": "ok", "data": {"1001": None}})
                )

                match2 = await radar.ingest_live_match(
                    owner_account_id=owner.id,
                    realm="na",
                    map_name="spaces/15_NE_north",
                    map_display_name="North",
                    match_group="pvp",
                    game_logic="Domination",
                    started_at=started + 600,
                    vehicles=[{"name": "OutagePlayer", "ship_id": 4178523856, "relation": 0}],
                    lang="zh",
                )

            await asyncio.wait_for(entered_sleep.wait(), timeout=2.0)
            assert wg_calls == 1
            # Mark match completed before retry wakes up
            doc2 = accounts.get_live_match_internal(match2["id"])
            assert doc2 is not None
            doc2["status"] = "completed"
            accounts.save_live_match(doc2)

            sleep_gate.set()
            while radar._bg_tasks:
                await asyncio.gather(*list(radar._bg_tasks))

            evs2: list[dict[str, object]] = []
            while not sub2.empty():
                evs2.append(sub2.get_nowait())

        # Must NOT have retried WG API or published a second radar.completed
        assert wg_calls == 1
        assert sum(1 for e in evs2 if e["type"] == "radar.completed") == 1
    finally:
        await wg.aclose()
        dbm.close()


@pytest.mark.asyncio
async def test_radar_stage2_retry_debouncer_coalesces_recoveries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from wows_bot.clients.wg_api import WGApiError
    from wows_bot.services import radar as radar_mod

    dbm, repo, accounts, wg, events, radar, owner = _seed_retry_env(tmp_path, "retry_coalesce")

    # Make player retry sleeps instant, while keeping the debounce sleep slightly longer
    # so both recoveries land in the same debounce window and coalesce into one merge.
    async def _selective_sleep(seconds: float) -> None:
        if seconds == radar_mod.STAGE2_RETRY_DEBOUNCE_SECONDS:
            await asyncio.sleep(0.05)
        else:
            await asyncio.sleep(0)

    monkeypatch.setattr(radar, "_sleep", _selective_sleep)
    monkeypatch.setattr(radar_mod.random, "uniform", lambda _a, _b: 1.0)

    calls_by_aid: dict[int, int] = {1001: 0, 2002: 0}

    async def _fake_ships_stats(_realm: str, account_id: int, **_kwargs: object) -> list[dict[str, object]]:
        calls_by_aid[account_id] += 1
        if calls_by_aid[account_id] == 1:
            raise WGApiError("WG API error (504) on na:/ships/stats/: SOURCE_NOT_AVAILABLE")
        return _make_ship_payload(4178523856 if account_id == 1001 else 4178524144, battles=25)

    monkeypatch.setattr(wg, "get_account_ships_stats", _fake_ships_stats)
    started = int(time.time()) - 60

    try:
        async with events.subscribe(owner.id) as sub:
            with respx.mock:
                respx.get("https://api.worldofwarships.com/wows/account/list/").mock(
                    return_value=httpx.Response(
                        200,
                        json={
                            "status": "ok",
                            "data": [
                                {"account_id": 1001, "nickname": "CoalesceA"},
                                {"account_id": 2002, "nickname": "CoalesceB"},
                            ],
                        },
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
                                    "nickname": "CoalesceA",
                                    "hidden_profile": False,
                                    "last_battle_time": started - 3600,
                                    "statistics": {"pvp": {"battles": 1800, "wins": 1000}},
                                },
                                "2002": {
                                    "account_id": 2002,
                                    "nickname": "CoalesceB",
                                    "hidden_profile": False,
                                    "last_battle_time": started - 3600,
                                    "statistics": {"pvp": {"battles": 1500, "wins": 750}},
                                },
                            },
                        },
                    )
                )
                respx.get("https://api.worldofwarships.com/wows/clans/accountinfo/").mock(
                    return_value=httpx.Response(
                        200, json={"status": "ok", "data": {"1001": None, "2002": None}}
                    )
                )

                match = await radar.ingest_live_match(
                    owner_account_id=owner.id,
                    realm="na",
                    map_name="spaces/15_NE_north",
                    map_display_name="North",
                    match_group="pvp",
                    game_logic="Domination",
                    started_at=started,
                    vehicles=[
                        {"name": "CoalesceA", "ship_id": 4178523856, "relation": 0},
                        {"name": "CoalesceB", "ship_id": 4178524144, "relation": 2},
                    ],
                    lang="zh",
                )

            while radar._bg_tasks:
                await asyncio.gather(*list(radar._bg_tasks))

            evs: list[dict[str, object]] = []
            while not sub.empty():
                evs.append(sub.get_nowait())

        # First pass radar.completed + ONE coalesced recovery radar.completed (NOT 3!)
        completed = [e["match"] for e in evs if e["type"] == "radar.completed"]
        assert len(completed) == 2
        by_name = {p["nickname"]: p for p in completed[-1]["players"]}
        assert by_name["CoalesceA"]["stats_status"] == "ok"
        assert by_name["CoalesceB"]["stats_status"] == "ok"
        saved = accounts.get_live_match_for_owner(match["id"], owner.id)
        assert saved is not None
        assert all(p["stats_status"] == "ok" for p in saved["players"])
    finally:
        await wg.aclose()
        dbm.close()


@pytest.mark.asyncio
async def test_radar_stage1_name_504_does_not_mark_hidden_and_recovers_in_stage2_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """When Stage-1A /account/list/ fails with 504, public players stay retrying (NEVER hidden) and recover."""
    from wows_bot.clients.wg_api import WGApiError
    from wows_bot.services import radar as radar_mod

    dbm, repo, accounts, wg, events, radar, owner = _seed_retry_env(tmp_path, "stage1_name_504")
    monkeypatch.setattr(radar_mod.random, "uniform", lambda _a, _b: 1.0)

    async def _fast_sleep(_seconds: float) -> None:
        await asyncio.sleep(0)

    monkeypatch.setattr(radar, "_sleep", _fast_sleep)

    # Simulate 504 on Stage-1A batch AND Stage-2 initial batch, then succeed on per-player retry!
    name_calls = 0

    async def _flaky_search_batch(realm: str, nicknames: list[str], *, priority: int = 0) -> dict[str, dict[str, object]]:
        nonlocal name_calls
        name_calls += 1
        if name_calls <= 2:
            raise WGApiError("WG API error (504) on na:/account/list/: SOURCE_NOT_AVAILABLE", code=504, wg_message="SOURCE_NOT_AVAILABLE")
        directory = {
            "kabo0m939": {"account_id": 1001, "nickname": "KABo0m939"},
            "realhidden": {"account_id": 1002, "nickname": "RealHidden"},
        }
        return {n.lower(): directory[n.lower()] for n in nicknames if n.lower() in directory}

    started = int(time.time()) - 60

    async def _fake_info_batch(realm: str, aids: list[int], **kwargs: object) -> dict[int, dict[str, object]]:
        table = {
            1001: {
                "account_id": 1001,
                "nickname": "KABo0m939",
                "hidden_profile": False,
                "last_battle_time": started - 3600,
                "statistics": {"pvp": {"battles": 4308, "wins": 2174}},
            },
            1002: {
                "account_id": 1002,
                "nickname": "RealHidden",
                "hidden_profile": True,
                "last_battle_time": 0,
                "statistics": None,
            },
        }
        return {aid: table[aid] for aid in aids if aid in table}

    async def _fake_clan_batch(realm: str, aids: list[int], **kwargs: object) -> dict[int, dict[str, object] | None]:
        clans = {1001: {"tag": "HAI"}, 1002: {"tag": "OFART"}}
        return {aid: clans.get(aid) for aid in aids}

    async def _fake_ships(realm: str, aid: int, **kwargs: object) -> list[dict[str, object]]:
        assert aid == 1001  # Never called for genuinely hidden player 1002!
        return _make_ship_payload(4178523856, battles=60)

    monkeypatch.setattr(wg, "search_accounts_exact_batch", _flaky_search_batch)
    monkeypatch.setattr(wg, "get_accounts_info_batch", _fake_info_batch)
    monkeypatch.setattr(wg, "get_accounts_clan_batch", _fake_clan_batch)
    monkeypatch.setattr(wg, "get_account_ships_stats", _fake_ships)

    try:
        stage1_doc = await radar.ingest_live_match(
            owner_account_id=owner.id,
            realm="na",
            map_name="spaces/15_NE_north",
            map_display_name="North",
            match_group="pvp",
            game_logic="Domination",
            started_at=started,
            vehicles=[
                {"name": "KABo0m939", "ship_id": 4178523856, "relation": 0},
                {"name": "RealHidden", "ship_id": 4178524144, "relation": 2},
                {"name": "GhostNotFound", "ship_id": 4178524144, "relation": 2},
            ],
            lang="zh",
        )

        # Immediately after Stage-1 504: ZERO players falsely stamped hidden_profile!
        s1_by_name = {p["nickname"]: p for p in stage1_doc["players"]}
        assert s1_by_name["KABo0m939"]["hidden_profile"] is False
        assert s1_by_name["KABo0m939"]["stats_status"] == "retrying"
        assert s1_by_name["KABo0m939"]["post_status"] == "pending"
        assert stage1_doc["summary"]["friendly"]["hidden_count"] == 0
        assert "我方隐藏马：无" in stage1_doc["summary"]["briefing_zh"]

        # Let Stage 2 + exponential-backoff per-player retries finish
        while radar._bg_tasks:
            await asyncio.gather(*list(radar._bg_tasks))

        saved = accounts.get_live_match_internal(stage1_doc["id"])
        assert saved is not None
        by_name = {p["nickname"]: p for p in saved["players"]}

        # Public player fully recovered with account_id, clan, account stats, ship stats, and pre_ship_snapshot!
        kab = by_name["KABo0m939"]
        assert kab["hidden_profile"] is False
        assert kab["account_id"] == 1001
        assert kab["clan_tag"] == "HAI"
        assert kab["account_battles"] == 4308
        assert kab["account_wr"] == round((2174 / 4308) * 100.0, 2)
        assert kab["stats_status"] == "ok"
        assert kab["predicted_rating"] is not None
        assert kab["pre_ship_snapshot"] is not None
        assert kab["post_status"] == "pending"

        # Genuinely hidden player accurately detected from WG /account/info/
        hid = by_name["RealHidden"]
        assert hid["hidden_profile"] is True
        assert hid["account_id"] == 1002
        assert hid["clan_tag"] == "OFART"
        assert hid["predicted_tier"] == "hidden"
        assert hid["post_status"] == "hidden"

        # Truly non-existent nickname marked unavailable/unresolved — NEVER falsely hidden!
        ghost = by_name["GhostNotFound"]
        assert ghost["hidden_profile"] is False
        assert ghost["account_id"] is None
        assert ghost["stats_status"] == "unavailable"
        assert ghost["post_status"] == "unresolved"

        # Team summary counts only the 1 truly hidden enemy, never the unavailable player
        assert saved["summary"]["friendly"]["hidden_count"] == 0
        assert saved["summary"]["enemy"]["hidden_count"] == 1
    finally:
        await wg.aclose()
        dbm.close()


@pytest.mark.asyncio
async def test_radar_stage1b_independent_clan_and_info_504_recovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Stage-1B /clans/accountinfo/ 504 never drops /account/info/, and /account/info/ 504 recovers in Stage 2."""
    from wows_bot.clients.wg_api import WGApiError
    from wows_bot.services import radar as radar_mod

    dbm, repo, accounts, wg, events, radar, owner = _seed_retry_env(tmp_path, "stage1_name_504")
    monkeypatch.setattr(radar_mod.random, "uniform", lambda _a, _b: 1.0)
    started = int(time.time()) - 60

    info_calls = 0
    clan_calls = 0

    async def _search_ok(realm: str, nicknames: list[str], *, priority: int = 0) -> dict[str, dict[str, object]]:
        return {"alpha": {"account_id": 2001, "nickname": "Alpha"}}

    async def _flaky_info(realm: str, aids: list[int], **kwargs: object) -> dict[int, dict[str, object]]:
        nonlocal info_calls
        info_calls += 1
        if info_calls == 1:
            raise WGApiError("WG API error (504) on na:/account/info/: SOURCE_NOT_AVAILABLE", code=504, wg_message="SOURCE_NOT_AVAILABLE")
        return {
            2001: {
                "account_id": 2001,
                "nickname": "Alpha",
                "hidden_profile": False,
                "last_battle_time": started - 1200,
                "statistics": {"pvp": {"battles": 3000, "wins": 1650}},
            }
        }

    async def _flaky_clan(realm: str, aids: list[int], **kwargs: object) -> dict[int, dict[str, object] | None]:
        nonlocal clan_calls
        clan_calls += 1
        if clan_calls == 1:
            raise WGApiError("WG API error (504) on na:/clans/accountinfo/: SOURCE_NOT_AVAILABLE", code=504, wg_message="SOURCE_NOT_AVAILABLE")
        return {2001: {"tag": "SQ8"}}

    async def _fake_ships(realm: str, aid: int, **kwargs: object) -> list[dict[str, object]]:
        return _make_ship_payload(4178523856, battles=50)

    monkeypatch.setattr(wg, "search_accounts_exact_batch", _search_ok)
    monkeypatch.setattr(wg, "get_accounts_info_batch", _flaky_info)
    monkeypatch.setattr(wg, "get_accounts_clan_batch", _flaky_clan)
    monkeypatch.setattr(wg, "get_account_ships_stats", _fake_ships)

    try:
        stage1_doc = await radar.ingest_live_match(
            owner_account_id=owner.id,
            realm="na",
            map_name="spaces/15_NE_north",
            map_display_name="North",
            match_group="pvp",
            game_logic="Domination",
            started_at=started,
            vehicles=[{"name": "Alpha", "ship_id": 4178523856, "relation": 0}],
            lang="zh",
        )
        assert stage1_doc["players"][0]["hidden_profile"] is False
        assert stage1_doc["players"][0]["account_battles"] is None

        while radar._bg_tasks:
            await asyncio.gather(*list(radar._bg_tasks))

        saved = accounts.get_live_match_internal(stage1_doc["id"])
        assert saved is not None
        p = saved["players"][0]
        assert p["hidden_profile"] is False
        assert p["account_battles"] == 3000
        assert p["account_wr"] == 55.0
        assert p["clan_tag"] == "SQ8"
        assert p["stats_status"] == "ok"
        assert p["predicted_rating"] is not None
    finally:
        await wg.aclose()
        dbm.close()


@pytest.mark.asyncio
async def test_search_accounts_exact_batch_bisects_validation_errors_and_raises_504(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """One malformed nickname (402/407) is isolated via bisection; 504 still raises WGApiError for retry."""
    from wows_bot.clients import wg_api as wg_api_mod
    from wows_bot.clients.wg_api import WGApiClient, WGApiError

    async def _no_sleep(_seconds: float) -> None:
        return None

    monkeypatch.setattr(wg_api_mod.asyncio, "sleep", _no_sleep)
    wg = WGApiClient("test_app_key", rate_per_sec=200.0)
    try:
        with respx.mock(assert_all_called=False) as mock:
            def _handle(request: httpx.Request) -> httpx.Response:
                search = request.url.params.get("search", "")
                names = search.split(",")
                if "x" in names:
                    return httpx.Response(
                        200,
                        json={"status": "error", "error": {"code": 407, "message": "NOT_ENOUGH_SEARCH_LENGTH"}},
                    )
                directory = {
                    "ValidOne": {"account_id": 101, "nickname": "ValidOne"},
                    "ValidTwo": {"account_id": 102, "nickname": "ValidTwo"},
                }
                return httpx.Response(
                    200,
                    json={"status": "ok", "data": [directory[n] for n in names if n in directory]},
                )

            mock.get("https://api.worldofwarships.com/wows/account/list/").mock(side_effect=_handle)
            res = await wg.search_accounts_exact_batch("na", ["ValidOne", "x", "ValidTwo"])
            assert set(res.keys()) == {"validone", "validtwo"}
            assert res["validone"]["account_id"] == 101
            assert res["validtwo"]["account_id"] == 102

        # Transient 504 SOURCE_NOT_AVAILABLE must still raise WGApiError (never silently return {})
        with respx.mock(assert_all_called=True) as mock:
            mock.get("https://api.worldofwarships.com/wows/account/list/").mock(
                return_value=httpx.Response(
                    200,
                    json={"status": "error", "error": {"code": 504, "message": "SOURCE_NOT_AVAILABLE"}},
                )
            )
            with pytest.raises(WGApiError):
                await wg.search_accounts_exact_batch("na", ["ValidOne", "ValidTwo"])

        # Request-wide auth/IP/disabled-method errors MUST raise immediately on 1 request (zero bisection!)
        for err_code, err_msg in (
            (407, "INVALID_APPLICATION_ID"),
            (407, "INVALID_IP_ADDRESS"),
            (407, "APPLICATION_IS_BLOCKED"),
            (404, "METHOD_DISABLED"),
        ):
            with respx.mock(assert_all_called=True) as mock:
                route = mock.get("https://api.worldofwarships.com/wows/account/list/").mock(
                    return_value=httpx.Response(
                        200,
                        json={"status": "error", "error": {"code": err_code, "message": err_msg}},
                    )
                )
                with pytest.raises(WGApiError):
                    await wg.search_accounts_exact_batch("na", ["ValidOne", "ValidTwo", "ValidThree", "ValidFour"])
                assert route.call_count == 1
    finally:
        await wg.aclose()


@pytest.mark.asyncio
async def test_radar_sustained_504_outage_stays_batched_and_bounded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A 12-player sustained /account/list/ 504 outage stays batched (O(waves), never N*waves) and settles to unavailable."""
    from wows_bot.clients.wg_api import WGApiError
    from wows_bot.services import radar as radar_mod

    dbm, repo, accounts, wg, events, radar, owner = _seed_retry_env(tmp_path, "sustained_504")
    monkeypatch.setattr(radar_mod.random, "uniform", lambda _a, _b: 1.0)

    async def _fast_sleep(_seconds: float) -> None:
        await asyncio.sleep(0)

    monkeypatch.setattr(radar, "_sleep", _fast_sleep)

    search_calls = 0

    async def _always_504(realm: str, nicknames: list[str], *, priority: int = 0) -> dict[str, dict[str, object]]:
        nonlocal search_calls
        search_calls += 1
        raise WGApiError("WG API error (504) on na:/account/list/: SOURCE_NOT_AVAILABLE", code=504, wg_message="SOURCE_NOT_AVAILABLE")

    monkeypatch.setattr(wg, "search_accounts_exact_batch", _always_504)

    try:
        vehicles = [
            {"name": f"Player_{i:02d}", "ship_id": 4178523856, "relation": 0 if i == 0 else (1 if i < 6 else 2)}
            for i in range(12)
        ]
        started = int(time.time()) - 60
        doc = await radar.ingest_live_match(
            owner_account_id=owner.id,
            realm="na",
            map_name="spaces/15_NE_north",
            map_display_name="North",
            match_group="pvp",
            game_logic="Domination",
            started_at=started,
            vehicles=vehicles,
            lang="zh",
        )
        while radar._bg_tasks:
            await asyncio.gather(*list(radar._bg_tasks))

        # 1 Stage-1A + 1 Stage-2 Pass-1 + ~6 backoff waves = <= 9 batched calls (NOT 12 * 7 = 84+)!
        assert search_calls <= 9
        saved = accounts.get_live_match_internal(doc["id"])
        assert saved is not None
        assert all(p["hidden_profile"] is False for p in saved["players"])
        assert all(p["stats_status"] == "unavailable" for p in saved["players"])
        assert all(p["post_status"] == "unresolved" for p in saved["players"])
        assert saved["summary"]["friendly"]["hidden_count"] == 0
        assert saved["summary"]["enemy"]["hidden_count"] == 0
        assert "我方隐藏马：无" in saved["summary"]["briefing_zh"]
        # Unobserved players still contribute to the 5.0 imputed prior
        assert saved["summary"]["friendly"]["imputed_predicted_rating"] == 5.0
    finally:
        await wg.aclose()
        dbm.close()


@pytest.mark.asyncio
async def test_radar_info_outage_does_not_block_ships_clan_only_recovers_and_missing_info_stays_unavailable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """/account/info/ 504 doesn't block /ships/stats/; clan-only 504 recovers on retry; {aid: None} stays unavailable."""
    from wows_bot.clients.wg_api import WGApiError
    from wows_bot.services import radar as radar_mod

    dbm, repo, accounts, wg, events, radar, owner = _seed_retry_env(tmp_path, "info_and_clan_iso")
    monkeypatch.setattr(radar_mod.random, "uniform", lambda _a, _b: 1.0)

    async def _fast_sleep(_seconds: float) -> None:
        await asyncio.sleep(0)

    monkeypatch.setattr(radar, "_sleep", _fast_sleep)
    started = int(time.time()) - 60

    # --- Case A: /account/info/ fails in Stage-1B & Pass-1, succeeds on retry wave; /ships/stats/ works immediately ---
    info_calls_a = 0
    clan_calls_a = 0

    async def _search_a(realm: str, nicknames: list[str], *, priority: int = 0) -> dict[str, dict[str, object]]:
        return {
            "infoout": {"account_id": 3001, "nickname": "InfoOut"},
            "clanout": {"account_id": 3002, "nickname": "ClanOut"},
            "goneacct": {"account_id": 3003, "nickname": "GoneAcct"},
        }

    async def _info_a(realm: str, aids: list[int], **kwargs: object) -> dict[int, dict[str, object]]:
        nonlocal info_calls_a
        info_calls_a += 1
        if info_calls_a <= 2:
            raise WGApiError("504", code=504, wg_message="SOURCE_NOT_AVAILABLE")
        return {
            3001: {
                "account_id": 3001,
                "nickname": "InfoOut",
                "hidden_profile": False,
                "last_battle_time": started - 3600,
                "statistics": {"pvp": {"battles": 2500, "wins": 1350}},
            },
            3002: {
                "account_id": 3002,
                "nickname": "ClanOut",
                "hidden_profile": False,
                "last_battle_time": started - 3600,
                "statistics": {"pvp": {"battles": 1800, "wins": 900}},
            },
            # 3003 intentionally absent -> WG returned null for deleted account
        }

    async def _clan_a(realm: str, aids: list[int], **kwargs: object) -> dict[int, dict[str, object] | None]:
        nonlocal clan_calls_a
        clan_calls_a += 1
        if clan_calls_a <= 2:
            raise WGApiError("504", code=504, wg_message="SOURCE_NOT_AVAILABLE")
        return {3001: {"tag": "ALPHA"}, 3002: {"tag": "BETA"}, 3003: None}

    async def _ships_a(realm: str, aid: int, **kwargs: object) -> list[dict[str, object]]:
        return _make_ship_payload(4178523856, battles=45)

    monkeypatch.setattr(wg, "search_accounts_exact_batch", _search_a)
    monkeypatch.setattr(wg, "get_accounts_info_batch", _info_a)
    monkeypatch.setattr(wg, "get_accounts_clan_batch", _clan_a)
    monkeypatch.setattr(wg, "get_account_ships_stats", _ships_a)

    try:
        doc = await radar.ingest_live_match(
            owner_account_id=owner.id,
            realm="na",
            map_name="spaces/15_NE_north",
            map_display_name="North",
            match_group="pvp",
            game_logic="Domination",
            started_at=started,
            vehicles=[
                {"name": "InfoOut", "ship_id": 4178523856, "relation": 0},
                {"name": "ClanOut", "ship_id": 4178523856, "relation": 1},
            ],
            lang="zh",
        )
        while radar._bg_tasks:
            await asyncio.gather(*list(radar._bg_tasks))

        saved = accounts.get_live_match_internal(doc["id"])
        assert saved is not None
        by_name = {p["nickname"]: p for p in saved["players"]}
        assert by_name["InfoOut"]["stats_status"] == "ok"
        assert by_name["InfoOut"]["predicted_rating"] is not None
        assert by_name["InfoOut"]["pre_ship_snapshot"] is not None
        assert by_name["InfoOut"]["account_battles"] == 2500
        assert by_name["InfoOut"]["clan_tag"] == "ALPHA"
        assert by_name["ClanOut"]["clan_tag"] == "BETA"

        # --- Case B: /account/info/ succeeds in Stage-1B with {3003: None}, /clans/accountinfo/ fails twice then recovers ---
        clan_calls_b = 0

        async def _info_b(realm: str, aids: list[int], **kwargs: object) -> dict[int, dict[str, object]]:
            return {
                3002: {
                    "account_id": 3002,
                    "nickname": "ClanOut",
                    "hidden_profile": False,
                    "last_battle_time": started - 3600,
                    "statistics": {"pvp": {"battles": 1800, "wins": 900}},
                }
                # 3003 missing -> info_not_found
            }

        async def _clan_b(realm: str, aids: list[int], **kwargs: object) -> dict[int, dict[str, object] | None]:
            nonlocal clan_calls_b
            clan_calls_b += 1
            if clan_calls_b <= 2:
                raise WGApiError("504", code=504, wg_message="SOURCE_NOT_AVAILABLE")
            return {3002: {"tag": "CLANOK"}}

        monkeypatch.setattr(wg, "get_accounts_info_batch", _info_b)
        monkeypatch.setattr(wg, "get_accounts_clan_batch", _clan_b)

        doc_b = await radar.ingest_live_match(
            owner_account_id=owner.id,
            realm="na",
            map_name="spaces/15_NE_north",
            map_display_name="North",
            match_group="pvp",
            game_logic="Domination",
            started_at=started - 600,
            vehicles=[
                {"name": "ClanOut", "ship_id": 4178523856, "relation": 0},
                {"name": "GoneAcct", "ship_id": 4178524144, "relation": 2},
            ],
            lang="zh",
        )
        # Immediately after Stage 1B: ClanOut's /account/info/ was NOT discarded by clan 504!
        s1_b = {p["nickname"]: p for p in doc_b["players"]}
        assert s1_b["ClanOut"]["account_battles"] == 1800
        assert s1_b["GoneAcct"]["stats_status"] == "unavailable"
        assert s1_b["GoneAcct"]["hidden_profile"] is False

        while radar._bg_tasks:
            await asyncio.gather(*list(radar._bg_tasks))

        saved_b = accounts.get_live_match_internal(doc_b["id"])
        assert saved_b is not None
        by_name_b = {p["nickname"]: p for p in saved_b["players"]}
        # Clan tag recovered via batched retry even though /account/info/ & /ships/stats/ succeeded in Pass 1!
        assert by_name_b["ClanOut"]["clan_tag"] == "CLANOK"
        # Missing /account/info/ entry stayed unavailable/unresolved (NOT overwritten to ok/pending!)
        assert by_name_b["GoneAcct"]["stats_status"] == "unavailable"
        assert by_name_b["GoneAcct"]["post_status"] == "unresolved"
        assert by_name_b["GoneAcct"]["hidden_profile"] is False
    finally:
        await wg.aclose()
        dbm.close()


@pytest.mark.asyncio
async def test_radar_late_recovery_baseline_guard_terminal_cleanup_and_wg_disabled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Late recovery after battle recorded skips pre_ship_snapshot; terminal match clears retrying; disabled WG marks unavailable."""
    from wows_bot.clients.wg_api import WGApiError
    from wows_bot.services import radar as radar_mod

    dbm, repo, accounts, wg, events, radar, owner = _seed_retry_env(tmp_path, "late_and_terminal")
    monkeypatch.setattr(radar_mod.random, "uniform", lambda _a, _b: 1.0)

    async def _fast_sleep(_seconds: float) -> None:
        await asyncio.sleep(0)

    monkeypatch.setattr(radar, "_sleep", _fast_sleep)
    started = int(time.time()) - 120

    try:
        # 1. Late recovery where last_battle_time already advanced >= started_at - 60:
        #    display stats load (stats_status="ok") but pre_ship_snapshot is None and post_status="unresolved".
        name_calls = 0

        async def _late_search(realm: str, nicknames: list[str], *, priority: int = 0) -> dict[str, dict[str, object]]:
            nonlocal name_calls
            name_calls += 1
            if name_calls <= 2:
                raise WGApiError("504", code=504, wg_message="SOURCE_NOT_AVAILABLE")
            return {"latecap": {"account_id": 4001, "nickname": "LateCap"}}

        async def _late_info(realm: str, aids: list[int], **kwargs: object) -> dict[int, dict[str, object]]:
            return {
                4001: {
                    "account_id": 4001,
                    "nickname": "LateCap",
                    "hidden_profile": False,
                    "last_battle_time": started + 30,  # Current battle already entered WG counters!
                    "statistics": {"pvp": {"battles": 1200, "wins": 600}},
                }
            }

        async def _late_clan(realm: str, aids: list[int], **kwargs: object) -> dict[int, dict[str, object] | None]:
            return {4001: None}

        async def _late_ships(realm: str, aid: int, **kwargs: object) -> list[dict[str, object]]:
            return _make_ship_payload(4178523856, battles=30)

        monkeypatch.setattr(wg, "search_accounts_exact_batch", _late_search)
        monkeypatch.setattr(wg, "get_accounts_info_batch", _late_info)
        monkeypatch.setattr(wg, "get_accounts_clan_batch", _late_clan)
        monkeypatch.setattr(wg, "get_account_ships_stats", _late_ships)

        doc1 = await radar.ingest_live_match(
            owner_account_id=owner.id,
            realm="na",
            map_name="spaces/15_NE_north",
            map_display_name="North",
            match_group="pvp",
            game_logic="Domination",
            started_at=started,
            vehicles=[{"name": "LateCap", "ship_id": 4178523856, "relation": 0}],
            lang="zh",
        )
        while radar._bg_tasks:
            await asyncio.gather(*list(radar._bg_tasks))

        saved1 = accounts.get_live_match_internal(doc1["id"])
        assert saved1 is not None
        p1 = saved1["players"][0]
        assert p1["stats_status"] == "ok"
        assert p1["predicted_rating"] is not None
        assert p1["pre_ship_snapshot"] is None
        assert p1["post_status"] == "unresolved"

        # 2. Match becoming terminal while retrying suppresses stale radar.player_resolved and clears 'retrying'
        retry_gate = asyncio.Event()
        wake_gate = asyncio.Event()

        async def _gated_search(realm: str, nicknames: list[str], *, priority: int = 0) -> dict[str, dict[str, object]]:
            raise WGApiError("504", code=504, wg_message="SOURCE_NOT_AVAILABLE")

        async def _gated_sleep(_seconds: float) -> None:
            retry_gate.set()
            await wake_gate.wait()

        monkeypatch.setattr(wg, "search_accounts_exact_batch", _gated_search)
        monkeypatch.setattr(radar, "_sleep", _gated_sleep)

        async with events.subscribe(owner.id) as sub:
            doc2 = await radar.ingest_live_match(
                owner_account_id=owner.id,
                realm="na",
                map_name="spaces/15_NE_north",
                map_display_name="North",
                match_group="pvp",
                game_logic="Domination",
                started_at=started - 900,
                vehicles=[{"name": "TermCap", "ship_id": 4178523856, "relation": 0}],
                lang="zh",
            )
            await asyncio.wait_for(retry_gate.wait(), timeout=2.0)
            # Drain events from Pass 1, then mark match completed (simulating replay attachment)
            while not sub.empty():
                sub.get_nowait()
            cur2 = accounts.get_live_match_internal(doc2["id"])
            assert cur2 is not None
            cur2["status"] = "completed"
            radar_mod._finalize_retrying_players_if_terminal(cur2)
            accounts.save_live_match(cur2)

            wake_gate.set()
            while radar._bg_tasks:
                await asyncio.gather(*list(radar._bg_tasks))

            late_events: list[dict[str, object]] = []
            while not sub.empty():
                late_events.append(sub.get_nowait())
            assert [e for e in late_events if e.get("type") == "radar.player_resolved"] == []

        saved2 = accounts.get_live_match_internal(doc2["id"])
        assert saved2 is not None
        assert saved2["players"][0]["stats_status"] == "unavailable"
        assert saved2["players"][0]["stats_retry_at"] is None

        # 3. With WG application_id disabled, human rows get stats_status="unavailable" (never stuck loading!)
        monkeypatch.setattr(wg, "application_id", "")
        monkeypatch.setattr(radar, "_sleep", _fast_sleep)
        doc3 = await radar.ingest_live_match(
            owner_account_id=owner.id,
            realm="na",
            map_name="spaces/15_NE_north",
            map_display_name="North",
            match_group="pvp",
            game_logic="Domination",
            started_at=started - 1800,
            vehicles=[{"name": "NoKeyCap", "ship_id": 4178523856, "relation": 0}],
            lang="zh",
        )
        while radar._bg_tasks:
            await asyncio.gather(*list(radar._bg_tasks))
        saved3 = accounts.get_live_match_internal(doc3["id"])
        assert saved3 is not None
        assert saved3["players"][0]["stats_status"] == "unavailable"
        assert saved3["players"][0]["hidden_profile"] is False
    finally:
        await wg.aclose()
        dbm.close()


@pytest.mark.asyncio
async def test_concurrent_cross_replica_radar_ingest_never_raises_unique_conflict_and_relays_stage2(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two RadarService instances sharing one SQLite DB (prod + staging) ingesting the same battle
    at the exact same instant must both succeed with the same match ID and relay Stage-2 updates."""
    dbm, repo, accounts, wg1, events1, radar1, owner = _seed_retry_env(tmp_path, "race_ingest")
    wg2 = WGApiClient("test_key", rate_per_sec=500.0)
    events2 = EventBus()
    radar2 = RadarService(repo, accounts, wg2, events2)

    started = int(time.time()) - 30
    both_in_stage1 = asyncio.Event()
    entered = 0

    async def _sync_search(realm: str, nicknames: list[str], *, priority: int = 0):
        nonlocal entered
        entered += 1
        if entered >= 2:
            both_in_stage1.set()
        await asyncio.wait_for(both_in_stage1.wait(), timeout=2.0)
        return {"racecap": {"account_id": 7001, "nickname": "RaceCap"}}

    async def _fake_info(realm: str, aids: list[int], *, priority: int = 0):
        return {
            7001: {
                "account_id": 7001,
                "nickname": "RaceCap",
                "hidden_profile": False,
                "last_battle_time": started - 1200,
                "statistics": {"pvp": {"battles": 1200, "wins": 650}},
            }
        }

    async def _fake_clan(realm: str, aids: list[int], *, priority: int = 0):
        return {7001: {"tag": "SQ8", "clan_id": 1}}

    async def _fake_ships(realm: str, aid: int, **_kwargs: object):
        return _make_ship_payload(4178523856, battles=35)

    for w in (wg1, wg2):
        monkeypatch.setattr(w, "search_accounts_exact_batch", _sync_search)
        monkeypatch.setattr(w, "get_accounts_info_batch", _fake_info)
        monkeypatch.setattr(w, "get_accounts_clan_batch", _fake_clan)
        monkeypatch.setattr(w, "get_account_ships_stats", _fake_ships)

    async def _fast_sleep(_seconds: float) -> None:
        await asyncio.sleep(0.01)

    monkeypatch.setattr(radar1, "_sleep", _fast_sleep)
    monkeypatch.setattr(radar2, "_sleep", _fast_sleep)

    try:
        async with events1.subscribe(owner.id) as sub1, events2.subscribe(owner.id) as sub2:
            kwargs = {
                "owner_account_id": owner.id,
                "realm": "na",
                "map_name": "spaces/57_RioDeJaneiro",
                "map_display_name": "57_RioDeJaneiro",
                "match_group": "pvp",
                "game_logic": "Domination",
                "started_at": started,
                "vehicles": [{"name": "RaceCap", "ship_id": 4178523856, "relation": 0}],
                "lang": "zh",
            }
            doc1, doc2 = await asyncio.gather(
                radar1.ingest_live_match(**kwargs),
                radar2.ingest_live_match(**kwargs),
            )
            assert doc1["id"] == doc2["id"]

            while radar1._bg_tasks or radar2._bg_tasks:
                tasks = list(radar1._bg_tasks) + list(radar2._bg_tasks)
                if tasks:
                    await asyncio.gather(*tasks)

            # Both replicas' WebSocket subscribers received radar.completed with resolved predictions!
            for sub in (sub1, sub2):
                evs: list[dict[str, object]] = []
                while not sub.empty():
                    evs.append(sub.get_nowait())
                completed = [e for e in evs if e.get("type") == "radar.completed"]
                assert completed, f"expected radar.completed event, got {evs}"
                assert completed[-1]["match"]["players"][0]["predicted_rating"] is not None  # type: ignore[index]
    finally:
        await wg1.aclose()
        await wg2.aclose()
        dbm.close()


@pytest.mark.asyncio
async def test_poller_survives_clan_504_and_worker_disables_deleted_discord_channel(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """WG /clans/accountinfo/ 504 must not abort battle polling, and Discord 404/10003 Unknown Channel
    must disable stale channel subscriptions without failing/retrying the render job."""
    from unittest.mock import AsyncMock

    from wows_bot.clients.pr_source import PRSourceClient
    from wows_bot.clients.wg_api import WGApiError
    from wows_bot.config import Settings
    from wows_bot.services.poller import PollerService
    from wows_bot.services.worker import WorkerRunner

    dbm = DatabaseManager(tmp_path / "discord_resilience.db").open()
    repo = Repository(dbm)
    accounts = AccountsRepository(dbm)
    settings = Settings(db_path=tmp_path / "discord_resilience.db", wg_application_id="test_key")
    wg = WGApiClient("test_key", rate_per_sec=500.0)
    pr_client = PRSourceClient(settings.wows_numbers_pr_url)
    try:
        sid = 4178523856
        repo.upsert_ships([ShipMeta(sid, "Satsuma", "萨摩", 11, "Battleship", "japan", False, True, "", "", "")])
        repo.upsert_pr_expected({sid: ExpectedShipValues(sid, 110000.0, 0.85, 51.0)})

        # Subscribe one player to TWO channels: one healthy, one deleted (404/10003)
        repo.set_subscription(
            realm="na",
            account_id=9001,
            nickname="PushCap",
            guild_id="g1",
            channel_id="ch_good",
            user_id="u1",
            enabled=True,
        )
        repo.set_subscription(
            realm="na",
            account_id=9001,
            nickname="PushCap",
            guild_id="g1",
            channel_id="ch_deleted",
            user_id="u1",
            enabled=True,
        )
        now = int(time.time())
        repo.save_ship_snapshots(
            "na",
            9001,
            {
                sid: {
                    "pvp_solo": {
                        "battles": 10,
                        "wins": 5,
                        "survived_battles": 5,
                        "damage_dealt": 1_000_000,
                        "frags": 10,
                        "xp": 15_000,
                        "damage_scouting": 100_000,
                        "art_agro": 5_000_000,
                        "torpedo_agro": 0,
                        "planes_killed": 10,
                        "main_hits": 200,
                        "main_shots": 600,
                        "max_damage_dealt": 150_000,
                        "max_frags_battle": 3,
                    }
                }
            },
            last_battle_time=now - 600,
            old_snapshots=None,
            nickname="PushCap",
            clan_id=42,
            clan_tag="SQ8",
            mark_seeded=True,
            daily_snapshot_date="2026-12-03",
        )

        poller = PollerService(settings, repo, wg, pr_client)
        monkeypatch.setattr(
            wg,
            "get_account_clan",
            AsyncMock(side_effect=WGApiError("WG API error (504) on na:/clans/accountinfo/: SOURCE_NOT_AVAILABLE", code=504)),
        )
        monkeypatch.setattr(
            wg,
            "get_account_ships_stats",
            AsyncMock(
                return_value=[
                    {
                        "ship_id": sid,
                        "pvp_solo": {
                            "battles": 11,
                            "wins": 6,
                            "survived_battles": 6,
                            "damage_dealt": 1_140_000,
                            "frags": 12,
                            "xp": 17_200,
                            "damage_scouting": 120_000,
                            "art_agro": 6_000_000,
                            "torpedo_agro": 0,
                            "planes_killed": 12,
                            "main_battery": {"hits": 225, "shots": 660},
                            "max_damage_dealt": 150_000,
                            "max_frags_battle": 3,
                        },
                    }
                ]
            ),
        )

        group_ids = await poller.process_player_diff(
            "na", 9001, nickname="PushCap", last_battle_time=now - 60
        )
        assert len(group_ids) == 1
        mg_id = group_ids[0]
        group = repo.get_match_group_with_records(mg_id)
        assert group is not None and group["records"][0]["clan_tag"] == "SQ8"

        class _FakeNotFound(Exception):
            status = 404
            code = 10003

        delivered: list[str] = []

        async def _deliver(channel_id: str, _img: bytes, _fname: str) -> str:
            if channel_id == "ch_deleted":
                raise _FakeNotFound("404 Not Found (error code: 10003): Unknown Channel")
            delivered.append(channel_id)
            return "msg_ok_1"

        fake_renderer = AsyncMock()
        fake_renderer.render_match_group = AsyncMock(return_value=b"png")
        worker = WorkerRunner(
            settings=settings,
            repo=repo,
            poller=poller,
            renderer=fake_renderer,
            deliver_image=_deliver,
            accounts_repo=accounts,
        )
        # Must NOT raise on 404/10003; must deliver to ch_good and disable ch_deleted!
        await worker._handle_render_and_post(mg_id)
        assert delivered == ["ch_good"]
        assert repo.get_target_channels_for_match_group(mg_id) == [("g1", "ch_good")]
    finally:
        await wg.aclose()
        await pr_client.aclose()
        dbm.close()


@pytest.mark.asyncio
async def test_vortex_ship_xp_sampling_and_hydration(tmp_path: Path) -> None:
    dbm = DatabaseManager(tmp_path / "vortex_xp.db").open()
    repo = Repository(dbm)
    accounts = AccountsRepository(dbm)
    wg = WGApiClient("test_key")
    events = EventBus()
    radar = RadarService(repo, accounts, wg, events, enable_vortex_xp_sampling=True)

    ship_id = 3760109552
    try:
        with respx.mock:
            respx.get("https://vortex.worldofwarships.com/api/accounts/101/ships/pvp/").mock(
                return_value=httpx.Response(
                    200,
                    json={
                        "status": "ok",
                        "data": {
                            "101": {
                                "hidden_profile": False,
                                "statistics": {
                                    str(ship_id): {
                                        "pvp": {
                                            "battles_count": 20,
                                            "wins": 10,
                                            "original_exp": 25000,  # avg_base=1250, avg_raw=25000/25=1000
                                            "scouting_damage": 600000,
                                            "art_agro": 20000000,
                                            "tpd_agro": 2000000,
                                            "planes_killed": 40,
                                            "survived": 10,
                                        }
                                    },
                                    "999": {"pvp": {"battles_count": 3, "wins": 1, "original_exp": 3000}},
                                },
                            }
                        },
                    },
                )
            )
            respx.get("https://vortex.worldofwarships.com/api/accounts/102/ships/pvp/").mock(
                return_value=httpx.Response(
                    200,
                    json={
                        "status": "ok",
                        "data": {
                            "102": {
                                "hidden_profile": False,
                                "statistics": {
                                    str(ship_id): {
                                        "pvp": {
                                            "battles_count": 20,
                                            "wins": 10,
                                            "original_exp": 30000,  # avg_base=1500, avg_raw=30000/25=1200
                                            "scouting_damage": 800000,
                                            "art_agro": 24000000,
                                            "tpd_agro": 2000000,
                                            "planes_killed": 60,
                                            "survived": 12,
                                        }
                                    }
                                },
                            }
                        },
                    },
                )
            )
            s1 = await wg.fetch_vortex_account_ships_pvp("na", 101)
            s2 = await wg.fetch_vortex_account_ships_pvp("na", 102)

        assert len(s1) == 1
        assert s1[0]["avg_base_xp"] == pytest.approx(1250.0)
        assert s1[0]["avg_raw_xp"] == pytest.approx(1000.0)
        accounts.record_ship_population_samples(s1)
        accounts.record_ship_population_samples(s2)

        pop = accounts.get_ship_population_baselines([ship_id])
        assert pop[ship_id]["xp_sample_players"] == 2.0
        assert pop[ship_id]["xp_total_battles"] == 40.0
        assert pop[ship_id]["avg_raw_xp"] == pytest.approx(1100.0)
        assert pop[ship_id]["avg_base_xp"] == pytest.approx(1375.0)

        # Cooldown filter skips already-sampled accounts.
        assert accounts.filter_unsampled_vortex_accounts("na", [101, 102], limit=3) == [101, 102]
        accounts.mark_vortex_accounts_sampled("na", [101])
        assert accounts.filter_unsampled_vortex_accounts("na", [101, 102], limit=3) == [102]

        # Historical stored match missing `expected_raw_xp` gets hydrated from single-ship baseline.
        match_doc = {
            "realm": "na",
            "match_group": "pvp",
            "players": [
                {
                    "ship_id": ship_id,
                    "post_source": "replay",
                    "actual_breakdown": {"expected_damage": 65000.0, "time_factor": 1.0},
                }
            ],
        }
        still_missing = radar.hydrate_ship_xp_baselines(match_doc)
        assert still_missing is False
        assert match_doc["players"][0]["actual_breakdown"]["expected_raw_xp"] == pytest.approx(1100.0)
        assert match_doc["players"][0]["actual_breakdown"]["expected_raw_xp_source"] == "ship_vortex"
    finally:
        await wg.aclose()
        dbm.close()
