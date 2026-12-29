"""Ranked battles through every step: modes, forecast, radar, post-game rating, history and recap."""

from __future__ import annotations

import asyncio
import math
import time
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx
from test_accounts_and_api import _build_test_app
from test_admin_console import NOW, _match
from test_win_estimate import _player

from wows_bot.clients.wg_api import WGApiClient
from wows_bot.db.accounts_repo import AccountsRepository
from wows_bot.db.repository import DatabaseManager, Repository, ShipMeta
from wows_bot.services.battle_recap import recap_entry
from wows_bot.services.events import EventBus
from wows_bot.services.match_modes import is_random, is_ranked
from wows_bot.services.pr import ExpectedShipValues
from wows_bot.services.radar import (
    RadarService,
    _apply_account_info,
    _confirmed_unplayed,
    _ranked_record,
    serialize_match_for_client,
    serialize_player_for_client,
)
from wows_bot.services.rating import RANKED_EXPECTATION_RATIOS, rate_actual_match_v2
from wows_bot.services.stats_builder import enrich_battle_record_rating
from wows_bot.services.win_estimate import MAX_LOGIT, TEAM_SLOPE, estimate_match, player_strength

SHIP, OTHER = 4178523856, 4178524144
META = {
    SHIP: ShipMeta(SHIP, "Shimakaze", "岛风", 10, "Destroyer", "japan", False, False, "", "", ""),
    OTHER: ShipMeta(OTHER, "Montana", "蒙大拿", 10, "Battleship", "usa", False, False, "", "", ""),
}
EXPECTED = {
    SHIP: ExpectedShipValues(SHIP, 45_000.0, 0.8, 50.0),
    OTHER: ExpectedShipValues(OTHER, 95_000.0, 0.85, 50.0),
}


def _team(size: int, *, ours: dict[str, Any] | None = None, theirs: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    return [
        *[_player("friendly", is_self=i == 0, **(ours or {})) for i in range(size)],
        *[_player("enemy", **(theirs or {})) for _ in range(size)],
    ]


def test_mode_names() -> None:
    assert all(is_ranked(g) for g in ("ranked", "Ranked", "rank_solo")) and not is_ranked("pvp")
    assert is_random("pvp_div2") and not is_random("ranked")
    assert not any(is_ranked(g) or is_random(g) for g in ("clan", "brawl", "event", "", None))


@pytest.mark.parametrize("size", [5, 6, 7])
def test_ranked_battles_get_a_forecast_at_every_team_size(size: int) -> None:
    even = estimate_match(_team(size), match_group="ranked")
    assert even is not None and even["win_probability"] == 0.5 and even["model_version"] == "wr1"
    better = estimate_match(_team(size, ours={"ranked_battles": 400, "ranked_wr": 58.0}), match_group="ranked")
    worse = estimate_match(_team(size, theirs={"ranked_battles": 400, "ranked_wr": 58.0}), match_group="ranked")
    assert better["win_probability"] > 0.65
    assert better["win_probability"] + worse["win_probability"] == pytest.approx(1.0, abs=1e-3)


def test_ranked_needs_two_thirds_of_each_team_known() -> None:
    players = _team(7)
    for p in players[:2]:
        p["hidden_profile"] = True
    assert estimate_match(players, match_group="ranked")["unknown_count"] == 2
    players[2]["hidden_profile"] = True
    assert estimate_match(players, match_group="ranked") is None
    assert estimate_match(_team(7), match_group="pvp") is None  # random battles still need eight
    assert estimate_match(_team(2), match_group="ranked") is None


def test_ranked_record_counts_by_its_size_and_against_expectation() -> None:
    base = player_strength(_player("friendly"))
    few = player_strength(_player("friendly", ranked_battles=5, ranked_wr=80.0))
    many = player_strength(_player("friendly", ranked_battles=1500, ranked_wr=56.0))
    assert base < few < many
    assert player_strength(_player("friendly", ranked_battles=1500, ranked_wr=45.0)) < base
    assert player_strength(_player("friendly", ranked_battles=0, ranked_wr=None)) == base
    # A strong random player with a merely good ranked record is rated down.
    strong = {"wr": 60.0, "pr": 2100}
    assert player_strength(_player("friendly", **strong, ranked_battles=800, ranked_wr=52.0)) < player_strength(
        _player("friendly", **strong)
    )
    assert player_strength(_player("friendly", ranked_battles=800, ranked_wr=60.0, hidden_profile=True)) is None


def test_ranked_forecast_is_the_logit_of_the_strengths_clients_get() -> None:
    players = _team(7, ours={"ranked_battles": 300, "ranked_wr": 53.0})
    gap = sum(player_strength(p) * (1 if p["team"] == "friendly" else -1) for p in players)
    logit = max(-MAX_LOGIT, min(MAX_LOGIT, TEAM_SLOPE * gap))
    est = estimate_match(players, match_group="ranked")
    assert est["win_probability"] == pytest.approx(1 / (1 + math.exp(-logit)), abs=1e-3)


def _rate(*, ranked: bool, scale: tuple[float, ...] = (1.0,) * 5, ship: int = SHIP, **extra: Any) -> dict[str, Any]:
    """A battle at `scale` times what the ship is expected to do in random battles."""
    from wows_bot.services.rating import _V2_OBJECTIVE_BASELINES, _utility_baselines

    meta, exp = META[ship], EXPECTED[ship]
    util = _utility_baselines(ship, tier=10, ship_type=meta.ship_type, population_baselines=None)
    return rate_actual_match_v2(
        ship_id=ship, tier=10, ship_type=meta.ship_type, battles_delta=10, wins_delta=5,
        damage_delta=round(10 * exp.average_damage * scale[0]), frags_delta=round(10 * exp.average_frags * scale[1]),
        spotting_delta=round(10 * util["spotting"] * scale[2]), potential_delta=round(10 * util["potential"] * scale[3]),
        planes_delta=0, capture_points=60 * _V2_OBJECTIVE_BASELINES[meta.ship_type] * scale[4],
        attribution_status="diluted", predicted_rating=None, expected_map=EXPECTED, ships_meta=META,
        ranked=ranked, **extra,
    )


@pytest.mark.parametrize("ship", [SHIP, OTHER])
def test_a_usual_ranked_battle_rates_like_a_usual_random_one(ship: int) -> None:
    usual = RANKED_EXPECTATION_RATIOS[META[ship].ship_type]
    random, ranked = _rate(ranked=False, ship=ship), _rate(ranked=True, scale=usual, ship=ship)
    assert ranked["actual_rating"] == pytest.approx(random["actual_rating"], abs=0.25)  # frags are whole numbers
    same_numbers = _rate(ranked=False, scale=usual, ship=ship)
    assert ranked["actual_classic_pr"] == same_numbers["actual_classic_pr"]
    if ship == SHIP:
        assert same_numbers["actual_rating"] < ranked["actual_rating"] - 0.3


def test_ranked_replays_are_not_scaled_by_length_twice() -> None:
    def rate(ranked: bool) -> dict[str, Any]:
        return rate_actual_match_v2(
            ship_id=SHIP, tier=10, ship_type="Destroyer", battles_delta=1, wins_delta=1, damage_delta=45_000,
            frags_delta=1, spotting_delta=30_000, potential_delta=400_000, planes_delta=0, attribution_status="exact",
            predicted_rating=5.0, expected_map=EXPECTED, ships_meta=META, post_source="replay", raw_xp=1000,
            duration_sec=500, match_xp_context={"lobby_median_raw_xp": 900.0, "valid_xp_count": 14}, ranked=ranked,
        )

    assert rate(False)["breakdown"]["time_factor"] < 1.0 == rate(True)["breakdown"]["time_factor"]
    assert rate(True)["signal_tier"] == "replay_verified"


def test_history_rates_ranked_battles_like_the_radar() -> None:
    record = {
        "ship_id": SHIP, "ship_tier": 10, "battles_delta": 1, "wins_delta": 1, "damage_delta": 60_000, "frags_delta": 2,
        "spotting_delta": 20_000, "potential_delta": 500_000, "planes_delta": 0, "survived_delta": 1,
    }
    common: dict[str, Any] = {"expected_map": EXPECTED, "ships_meta": META}
    history = enrich_battle_record_rating({**record, "battle_type": "rank_solo"}, **common)
    radar = rate_actual_match_v2(
        ship_id=SHIP, tier=10, ship_type="Destroyer", battles_delta=1, wins_delta=1, damage_delta=60_000, frags_delta=2,
        spotting_delta=20_000, potential_delta=500_000, planes_delta=0, attribution_status="exact", predicted_rating=5.0,
        post_source="wg_api", survived=True, ranked=True, **common,
    )
    assert history["impact_rating"] == radar["actual_rating"]
    assert history["impact_rating"] > enrich_battle_record_rating({**record, "battle_type": "pvp_solo"}, **common)["impact_rating"]


def test_ranked_battles_in_a_ship_are_not_a_first_battle() -> None:
    assert _confirmed_unplayed({"pvp": {"battles": 0}, "rank_solo": {"battles": 0}})
    assert not _confirmed_unplayed({"pvp": {"battles": 0}, "rank_solo": {"battles": 12}})


def test_a_player_found_to_be_hidden_later_keeps_no_ranked_record() -> None:
    late = _player("enemy", **_ranked_record([{"ship_id": SHIP, "rank_solo": _bucket(50, 30, 40_000)}], SHIP))
    assert serialize_player_for_client(late)["ranked_battles"] == 50
    late.update(strength=0.05, predicted_breakdown={"damage_ratio": 1.2})
    polled = {**late, "hidden_profile": True}  # the post-game poll only sets the flag
    _apply_account_info(late, {"hidden_profile": True}, now=NOW, unsupported_mode=False)
    for p in (late, polled):
        sent = serialize_player_for_client(p)
        assert not [k for k in sent if k.startswith("ranked_")] and sent["strength"] is None
        assert sent["predicted_breakdown"] == {}
    assert polled["strength"] == 0.05  # the stored forecast keeps its numbers


def test_missing_ranked_statistics_are_unknown_not_zero() -> None:
    partial = {"ship_id": SHIP, "rank_solo": {"battles": 800}}
    full = {"ship_id": OTHER, "rank_solo": _bucket(100, 55, 90_000)}
    broken = _ranked_record([partial], SHIP)
    assert set(broken.values()) == {None}
    assert player_strength(_player("friendly", **broken)) == player_strength(_player("friendly"))
    mixed = _ranked_record([partial, full], SHIP)
    assert (mixed["ranked_battles"], mixed["ranked_wr"], mixed["ranked_ship_battles"]) == (100, 55.0, None)
    assert set(_ranked_record([{"ship_id": SHIP, "pvp": _bucket(5, 2, 1)}], SHIP).values()) == {None}
    # Loaded, but never taken into ranked: a real zero.
    assert _ranked_record([full, {"ship_id": SHIP, "rank_solo": None}], SHIP)["ranked_ship_battles"] == 0


def _bucket(battles: int, wins: int, damage: int) -> dict[str, int]:
    return {
        "battles": battles, "wins": wins, "survived_battles": battles // 3, "damage_dealt": battles * damage,
        "frags": battles, "xp": battles * 1500, "damage_scouting": battles * 25_000, "art_agro": battles * 400_000,
        "torpedo_agro": battles * 50_000, "planes_killed": 0,
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("before", ["complete", "absent", "partial"])
async def test_ranked_battle_from_start_to_result(tmp_path: Path, before: str) -> None:
    """7v7 where the player only ever took this ship into ranked: roster, forecast, then the result.

    When ranked statistics are missing at the start, the first later answer must not count as one battle. When they
    are missing at the end, the result waits for the next answer.
    """
    dbm = DatabaseManager(tmp_path / "ranked.db").open()
    repo, accounts = Repository(dbm), AccountsRepository(dbm)
    wg = WGApiClient("test_key", rate_per_sec=500.0)
    radar = RadarService(repo, accounts, wg, EventBus())
    started = int(time.time()) - 120
    over = cut_short = False
    names = {1000 + i: f"Player{i}" for i in range(14)}
    hidden = 1013

    def ships(req: httpx.Request) -> httpx.Response:
        aid = int(req.url.params["account_id"])
        assert "rank_solo" in req.url.params["extra"]
        ours = aid < 1007
        extra = 1 if over else 0
        won = extra if ours else 0
        ranked = _bucket(200 + extra, (112 if ours else 96) + won, 50_000)
        data = [
            {"ship_id": SHIP, "pvp": _bucket(0, 0, 0), "rank_solo": ranked},
            {"ship_id": OTHER, "pvp": _bucket(3000, 1530, 95_000), "rank_solo": _bucket(100, 50, 90_000)},
        ]
        if not over and before == "absent":
            data = [{k: v for k, v in e.items() if k != "rank_solo"} for e in data]
        if (not over and before == "partial") or cut_short:
            data = [{**e, "rank_solo": {"battles": e["rank_solo"]["battles"]}} for e in data]
        return httpx.Response(200, json={"status": "ok", "data": {str(aid): data}})

    def info(req: httpx.Request) -> httpx.Response:
        data = {
            str(a): {
                "account_id": a, "nickname": n, "hidden_profile": a == hidden,
                "last_battle_time": 0 if a == hidden else started + (60 if over else -3600),
                "statistics": None if a == hidden else {"pvp": {"battles": 3000, "wins": 1530}},
            }
            for a, n in names.items()
        }
        return httpx.Response(200, json={"status": "ok", "data": data})

    try:
        repo.upsert_ships(list(META.values()))
        repo.upsert_pr_expected(EXPECTED)
        owner = accounts.create_email_account(
            email="u@example.com", password_hash="h", display_name="U", is_approved=True, email_verified=True
        )
        api = "https://api.worldofwarships.com/wows"
        with respx.mock:
            respx.get(f"{api}/account/list/").mock(return_value=httpx.Response(200, json={
                "status": "ok", "data": [{"account_id": a, "nickname": n} for a, n in names.items()]}))
            respx.get(f"{api}/account/info/").mock(side_effect=info)
            respx.get(f"{api}/clans/accountinfo/").mock(return_value=httpx.Response(200, json={"status": "ok", "data": {}}))
            respx.get(f"{api}/ships/stats/").mock(side_effect=ships)
            match = await radar.ingest_live_match(
                owner_account_id=owner.id, realm="na", map_name="spaces/15_NE_north", map_display_name="North",
                match_group="ranked", game_logic="Domination", started_at=started, lang="zh",
                vehicles=[
                    {"name": n, "ship_id": SHIP, "relation": 0 if a == 1000 else 1 if a < 1007 else 2}
                    for a, n in names.items()
                ],
            )
            await asyncio.gather(*list(radar._bg_tasks))

            loaded = serialize_match_for_client(accounts.get_live_match_for_owner(match["id"], owner.id))
            me = next(p for p in loaded["players"] if p["is_self"])
            if before != "complete":
                assert me["predicted_breakdown"]["first_battle_adj"] == 0.0  # unknown is not a first battle
                assert me["ranked_battles"] is None
                assert loaded["summary"]["win_estimate"]["win_probability"] == pytest.approx(0.5, abs=0.01)
                over = True
                await radar.process_postgame_poll(match["id"], attempt=0, lang="zh")
                final = accounts.get_live_match_for_owner(match["id"], owner.id)
                assert {p["post_status"] for p in final["players"]} == {"unresolved", "hidden"}
                assert not accounts.get_player_match_scores("na", 1000, mode="rank_solo")
                return
            assert (me["ranked_battles"], me["ranked_wr"]) == (300, 54.0)
            assert (me["ranked_ship_battles"], me["ranked_ship_wr"], me["ranked_ship_avg_damage"]) == (200, 56.0, 50_000)
            assert me["ship_battles"] == 0  # random battles only
            assert me["predicted_breakdown"]["first_battle_adj"] == 0.0
            assert me["predicted_breakdown"]["ship_weight"] > 0.5  # the ranked battles tell how they do in it
            secret = next(p for p in loaded["players"] if p["hidden_profile"])
            assert "ranked_battles" not in secret and secret["strength"] is None
            forecast = loaded["summary"]["win_estimate"]
            assert forecast["model_version"] == "wr1" and forecast["unknown_count"] == 1
            assert forecast["win_probability"] > 0.55 and forecast["damage_state"] != "unavailable"

            over = cut_short = True
            assert await radar.process_postgame_poll(match["id"], attempt=0, lang="zh") is False
            waiting = accounts.get_live_match_for_owner(match["id"], owner.id)
            assert {p["post_status"] for p in waiting["players"]} == {"pending", "hidden"}

            cut_short = False
            assert await radar.process_postgame_poll(match["id"], attempt=1, lang="zh") is True
            final = serialize_match_for_client(accounts.get_live_match_for_owner(match["id"], owner.id))
            assert (final["status"], final["outcome"]) == ("completed", "win")
            assert final["coverage"]["exact_count"] == 13
            me = next(p for p in final["players"] if p["is_self"])
            assert (me["actual_damage"], me["actual_win"]) == (50_000, True)
            assert me["actual_breakdown"]["expected_damage"] == pytest.approx(45_000 * 0.93)
            assert final["summary"]["win_estimate"] == forecast
            scores = accounts.get_player_match_scores("na", 1000, mode="rank_solo")
            assert len(scores) == 1 and not accounts.get_player_match_scores("na", 1000, mode="pvp")
    finally:
        await wg.aclose()
        dbm.close()


def _finished(xp: list[int | None], *, group: str = "ranked", outcome: str = "loss") -> dict[str, Any]:
    players = [
        {"team": "friendly", "is_self": i == 0, "post_status": "exact", "actual_base_xp": v, "actual_rating": 9.0 - i}
        for i, v in enumerate(xp)
    ]
    return {"id": "a", "started_at": 1, "outcome": outcome, "match_group": group, "summary": {}, "players": players}


@pytest.mark.parametrize(
    ("match", "verdict"),
    [
        (_finished([1500, 1200, 900]), "star_kept"),
        (_finished([1500, 1500, 900]), "valiant"),  # tied: only one of them keeps it
        (_finished([1200, 1500, 900]), "loss"),
        (_finished([None, None, None]), "valiant"),  # first by rating only
        (_finished([1500, 1200, 900], group="pvp"), "valiant"),
        (_finished([1500, 1200, 900], outcome="win"), "mvp"),
    ],
)
def test_star_kept_needs_the_top_base_xp_of_a_lost_ranked_battle(match: dict[str, Any], verdict: str) -> None:
    entry = recap_entry(match, None)
    assert entry is not None and entry["verdict"] == verdict


def test_recap_keeps_random_and_ranked_apart(tmp_path: Path) -> None:
    client, container, dbm = _build_test_app(tmp_path)
    try:
        acc = container.accounts
        me = acc.create_email_account(email="me@example.com", password_hash="h", display_name="me",
                                      is_approved=True, email_verified=True)
        acc.save_live_match(_match(me.id, "random", started=NOW - 3600))
        acc.save_live_match(_match(me.id, "ranked", started=NOW - 60) | {"match_group": "ranked"})
        acc.save_live_match(_match(me.id, "clan", started=NOW - 90) | {"match_group": "clan"})
        headers = {"Authorization": f"Bearer {container.auth.issue_access_token(me)}"}

        def ids(query: str) -> tuple[str, list[str]]:
            body = client.get(f"/api/v1/radar/recap?days=90{query}", headers=headers).json()
            return body["mode"], [m["id"] for d in body["days"] for m in d["matches"]]

        assert ids("") == ids("&mode=random") == ("random", ["random"])
        assert ids("&mode=ranked") == ("ranked", ["ranked"])
        assert client.get("/api/v1/radar/recap?mode=clan", headers=headers).status_code == 422
    finally:
        dbm.close()
