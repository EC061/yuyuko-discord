from __future__ import annotations

import copy
import math
from typing import Any

import pytest

from wows_bot.services.radar import (
    _build_match_summary,
    _confirmed_unplayed,
    match_summary_for_client,
    serialize_player_for_client,
)
from wows_bot.services.rating import predict_player_rating, summarize_teams_and_briefing
from wows_bot.services.win_estimate import estimate_match, player_strength


def _player(team: str, *, wr: float = 51.0, pr: int | None = 1100, is_self: bool = False, **extra: Any) -> dict[str, Any]:
    return {
        "team": team, "is_self": is_self, "is_bot": False, "hidden_profile": False,
        "account_battles": 5000, "account_wr": wr, "account_pr": pr, "predicted_rating": 5.0,
        "predicted_tier": "average", "predicted_breakdown": {"expected_damage": 80_000.0}, **extra,
    }


def _roster(friendly_wr: float = 51.0, enemy_wr: float = 51.0, *, me: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    self_player = _player("friendly", wr=friendly_wr, is_self=True) | (me or {})
    return [
        self_player,
        *[_player("friendly", wr=friendly_wr) for _ in range(11)],
        *[_player("enemy", wr=enemy_wr) for _ in range(12)],
    ]


def _estimate(players: list[dict[str, Any]]) -> dict[str, Any]:
    out = estimate_match(players, match_group="pvp")
    assert out is not None
    return out


def test_even_teams_are_a_coin_flip() -> None:
    est = _estimate(_roster())
    assert est["win_probability"] == 0.5
    assert abs(est["room_score"]) <= 2
    assert est["preliminary"] is False and est["unknown_count"] == 0


def test_estimate_is_symmetric_between_teams() -> None:
    ours, theirs = _estimate(_roster(54.0, 50.0)), _estimate(_roster(50.0, 54.0))
    assert ours["win_probability"] > 0.6
    assert ours["win_probability"] + theirs["win_probability"] == pytest.approx(1.0, abs=1e-3)


def test_own_strength_moves_win_chance_but_not_the_room() -> None:
    weak = _estimate(_roster(me={"account_wr": 45.0, "account_pr": 700}))
    strong = _estimate(_roster(me={"account_wr": 60.0, "account_pr": 2100}))
    assert weak["room_score"] == strong["room_score"]
    assert weak["self_contribution"] < 0 < strong["self_contribution"]
    assert weak["win_probability"] < strong["win_probability"]


def test_damage_goal_grows_as_the_room_gets_worse_until_out_of_reach() -> None:
    rooms = [_estimate(_roster(50.5, wr)) for wr in (51.0, 53.0, 60.0)]
    assert [r["damage_state"] for r in rooms] == ["needed", "stretch", "out_of_reach"]
    assert {r["damage_target"] for r in rooms} == {0.5}
    goals = [r["damage_goal"] for r in rooms]
    assert 0 < goals[0] < goals[1] < goals[2]


def test_damage_goal_moves_to_75_percent_when_ahead_then_stops() -> None:
    ahead, winning = _estimate(_roster(52.0, 51.0)), _estimate(_roster(58.0, 48.0))
    assert (ahead["damage_state"], ahead["damage_target"]) == ("stretch", 0.75)
    assert (winning["damage_state"], winning["damage_goal"]) == ("favoured", None)


def test_missing_expected_damage_gives_no_goal() -> None:
    est = _estimate(_roster(50.0, 52.0, me={"predicted_breakdown": {}}))
    assert (est["damage_state"], est["damage_goal"]) == ("unavailable", None)


def test_stage1_without_pr_is_preliminary() -> None:
    players = _roster(53.0, 50.0)
    for p in players:
        p.update(account_pr=None, predicted_rating=None, predicted_tier="pending")
    est = _estimate(players)
    assert est["preliminary"] is True
    assert est["win_probability"] > 0.5
    assert est["damage_state"] == "unavailable"


def test_hidden_players_are_counted_and_never_use_leftover_stats() -> None:
    players = _roster()
    players[-1].update(hidden_profile=True, account_wr=70.0)
    assert player_strength(players[-1]) is None
    est = _estimate(players)
    assert est["unknown_count"] == 1


@pytest.mark.parametrize("group", ["ranked", "cooperative", "event", "clan", ""])
def test_only_random_battles_are_estimated(group: str) -> None:
    assert estimate_match(_roster(), match_group=group) is None


def test_unusable_rosters_return_none() -> None:
    assert estimate_match([], match_group="pvp") is None
    assert estimate_match(_roster()[:-1], match_group="pvp") is None  # uneven teams
    with_bot = _roster()
    with_bot[-1]["is_bot"] = True
    assert estimate_match(with_bot, match_group="pvp") is None
    mostly_hidden = _roster()
    for p in mostly_hidden[12:20]:
        p["hidden_profile"] = True
    assert estimate_match(mostly_hidden, match_group="pvp") is None


def test_finished_battles_keep_their_forecast() -> None:
    players = _roster(53.0, 50.0)
    doc = {"match_group": "pvp"}
    doc["summary"] = _build_match_summary(doc, players, lang="zh")
    before = copy.deepcopy(doc["summary"]["win_estimate"])
    for p in players[1:5]:
        p["hidden_profile"] = True
    assert _build_match_summary(doc, players, lang="zh", finished=True)["win_estimate"] == before
    assert _build_match_summary(doc, players, lang="zh")["win_estimate"] != before
    # Any sign of a result freezes it, whichever update arrives first.
    for sign in ({"status": "completed"}, {"outcome": "loss"}, {"coverage": {"result_source": "replay"}}):
        assert _build_match_summary({**doc, **sign}, players, lang="zh")["win_estimate"] == before
    players[0]["post_source"] = "wg_api"
    assert _build_match_summary(doc, players, lang="zh")["win_estimate"] == before


@pytest.mark.parametrize("stored", [None, {"preliminary": True, "win_probability": 0.4}])
def test_results_never_replace_an_empty_or_preliminary_forecast(stored: dict[str, Any] | None) -> None:
    doc = {"match_group": "pvp", "summary": {"win_estimate": stored}}
    assert _build_match_summary(doc, _roster(), lang="zh", finished=True)["win_estimate"] == stored


def test_older_stored_matches_get_an_estimate_when_read() -> None:
    doc = {"match_group": "pvp", "summary": {"edge": "even"}, "players": _roster(53.0, 50.0)}
    assert match_summary_for_client(doc)["win_estimate"]["win_probability"] > 0.5
    assert "win_estimate" not in doc["summary"]
    known_none = {**doc, "summary": {"edge": "even", "win_estimate": None}}
    assert match_summary_for_client(known_none)["win_estimate"] is None


def test_first_battle_in_a_ship_lowers_the_predicted_rating() -> None:
    def rating(**kwargs: Any) -> float:
        return predict_player_rating(
            ship_id=1, tier=10, ship_type="Cruiser", hidden_profile=False, account_battles=3000,
            account_wr=52.0, account_pr=1300.0, class_tier_stats=None, expected_map={}, ships_meta={}, **kwargs,
        )["predicted_rating"]

    unknown = rating(ship_stats=None)
    assert rating(ship_stats=None, first_battle_in_ship=True) == pytest.approx(unknown - 0.5)
    played = {"battles": 30, "win_rate": 52.0, "avg_damage": 60_000.0, "avg_frags": 0.8}
    assert rating(ship_stats=played, first_battle_in_ship=True) == rating(ship_stats=played)


def test_only_hidden_profiles_use_the_lower_rating_prior() -> None:
    hidden = {"team": "friendly", "hidden_profile": True, "predicted_rating": None}
    unavailable = {**hidden, "hidden_profile": False}
    assert summarize_teams_and_briefing([hidden])["friendly"]["imputed_predicted_rating"] == 4.7
    assert summarize_teams_and_briefing([unavailable])["friendly"]["imputed_predicted_rating"] == 5.0


@pytest.mark.parametrize(
    ("entry", "unplayed"),
    [(None, True), ({"pvp": {"battles": 0}}, True), ({"pvp": {"battles": 3}}, False),
     ({}, False), ({"pvp": None}, False), ({"pvp": {}}, False)],
)
def test_missing_ship_battle_counts_are_not_a_first_battle(entry: dict[str, Any] | None, unplayed: bool) -> None:
    assert _confirmed_unplayed(entry) is unplayed


@pytest.mark.parametrize("breakdown", ["broken", 7, ["x"], None])
def test_malformed_breakdown_never_breaks_serialization(breakdown: Any) -> None:
    est = _estimate(_roster(50.0, 52.0, me={"predicted_breakdown": breakdown}))
    assert (est["damage_state"], est["damage_goal"]) == ("unavailable", None)


def test_pr_of_a_hidden_player_does_not_change_the_forecast() -> None:
    players = _roster(53.0, 51.0)
    for p in players:
        p["account_pr"] = None
    players[-1].update(hidden_profile=True)
    before = _estimate(players)
    players[-1]["account_pr"] = 2400
    assert _estimate(players) == before


def test_clients_get_each_players_strength_but_not_a_hidden_one() -> None:
    known = _player("enemy", wr=56.0, pr=1800)
    assert serialize_player_for_client(known)["strength"] == pytest.approx(player_strength(known), abs=1e-4)
    assert serialize_player_for_client({**known, "hidden_profile": True})["strength"] is None


def test_strengths_are_frozen_with_the_forecast() -> None:
    players = _roster(53.0, 50.0)
    doc: dict[str, Any] = {"match_group": "pvp", "players": players}
    doc["summary"] = _build_match_summary(doc, players, lang="zh")
    before = [serialize_player_for_client(p)["strength"] for p in players]
    doc["outcome"] = "win"
    for p in players:  # late enrichment after the result
        p.update(account_wr=60.0, account_pr=2200)
    doc["summary"] = _build_match_summary(doc, players, lang="zh")
    assert [serialize_player_for_client(p)["strength"] for p in players] == before


def test_forecast_is_the_logit_of_the_strengths_clients_get() -> None:
    """The live view recomputes the forecast from the strengths; both must agree before anyone sinks."""
    players = _roster(53.0, 50.0)
    for pr in (1500, None):  # with PR, and at stage 1 without it
        for p in players:
            p["account_pr"] = pr
        est = _build_match_summary({"match_group": "pvp"}, players, lang="zh")["win_estimate"]
        gap = sum(p["strength"] * (1 if p["team"] == "friendly" else -1) for p in players)
        assert est["win_probability"] == pytest.approx(1 / (1 + math.exp(-1.3 * gap)), abs=1e-3)
