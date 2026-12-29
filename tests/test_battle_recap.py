from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from test_accounts_and_api import _build_test_app
from test_admin_console import NOW, _match

from wows_bot.services.battle_recap import (
    build_recap,
    drop_duplicate_battles,
    match_verdict,
    recap_entry,
    recap_start,
    team_rank,
)
from wows_bot.services.divisions import division_size


def _entry(started_at: int, outcome: str, room: int | None, **extra: Any) -> dict[str, Any]:
    return {
        "id": f"m{started_at}", "started_at": started_at, "outcome": outcome, "ship_id": 1, "ship_tier": 10,
        "ship_name_zh": "大和", "ship_name_en": "Yamato", "room_score": room, "win_probability": None if room is None else (room + 100) / 200,
        "damage": 100_000.0, "frags": 1.0, "base_xp": 1500.0, "pr": 1600.0, "rating": 6.0, "survived": True,
        "team_rank": 3, "division_size": 1, "verdict": "win", **extra,
    }


@pytest.mark.parametrize(
    ("won", "room", "rank", "verdict"),
    [
        (True, -80, 2, "miracle"), (True, -80, 8, "comeback"), (True, 0, 1, "mvp"), (True, 0, 3, "feast"),
        (True, 60, 11, "carried"), (True, 0, 6, "win"), (True, None, None, "win"),
        (False, 60, 6, "throw"), (False, 60, 1, "valiant"), (False, -80, 2, "valiant"), (False, -80, 6, "doomed"),
        (False, 0, 12, "rough"), (False, 0, 6, "loss"), (False, None, None, "loss"),
    ],
)
def test_match_verdict(won: bool, room: int | None, rank: int | None, verdict: str) -> None:
    assert match_verdict(won=won, room_score=room, rank=rank, team_size=12) == verdict


def test_luck_compares_matchmaking_with_results() -> None:
    battles = [_entry(1_000_000 + i * 900, "win", -60) for i in range(5)] + [_entry(1_010_000, "loss", 60)]
    luck = build_recap(battles, tz=UTC)["luck"]
    assert (luck["expected_wins"], luck["wins"], luck["battles"]) == (1.8, 5, 6)
    assert luck["sigma"] is None  # too few battles
    assert build_recap(battles * 2, tz=UTC)["luck"]["sigma"] > 3
    assert (luck["uphill"], luck["uphill_wins"], luck["favoured"], luck["favoured_losses"]) == (5, 5, 1, 1)
    assert (luck["net_room"], luck["spread"]) == (-40, 60)


def test_unrated_and_drawn_battles_stay_out_of_luck_but_count_as_played() -> None:
    recap = build_recap([_entry(1_000_000, "win", None), _entry(1_000_900, "draw", 10)], tz=UTC)
    assert recap["totals"]["battles"] == 2
    assert recap["luck"]["battles"] == 0 and recap["luck"]["expected_wins"] is None
    assert build_recap([], tz=UTC) == {
        "totals": recap["totals"] | {k: None for k in recap["totals"]} | {"battles": 0, "wins": 0},
        "luck": recap["luck"], "days": [],
    }


def test_days_start_at_six_local_time() -> None:
    day = 1_767_225_600  # 2026-01-01T00:00:00Z
    battles = [_entry(day + h * 3600, "win", 0) for h in (5, 6, 29)]  # 05:00, 06:00, 05:00 next day
    dates = [(d["date"], len(d["matches"])) for d in build_recap(battles, tz=UTC)["days"]]
    assert dates == [("2026-01-01", 2), ("2025-12-31", 1)]
    # Two hours east, 05:00Z is already 07:00.
    assert build_recap(battles, tz=timezone(timedelta(hours=2)))["days"][-1]["date"] == "2026-01-01"


def test_splits_by_division_and_ship() -> None:
    battles = [
        _entry(1_000_000, "win", 0, division_size=1), _entry(1_000_900, "loss", 0, division_size=3),
        _entry(1_001_800, "win", 0, division_size=None, ship_id=2), _entry(1_002_700, "win", 0, division_size=3),
    ]
    day = build_recap(battles, tz=UTC)["days"][0]
    assert [(d["size"], d["battles"], d["win_rate"]) for d in day["divisions"]] == [(1, 1, 100.0), (3, 2, 50.0)]
    assert [(s["ship_id"], s["battles"]) for s in day["ships"]] == [(1, 3), (2, 1)]


def test_team_rank_needs_the_whole_team() -> None:
    me = {"team": "friendly", "post_status": "exact", "actual_base_xp": 900, "actual_rating": 5.0}
    mate = {**me, "actual_base_xp": 1200, "actual_rating": 4.0}
    enemy = {"team": "enemy", "actual_base_xp": 3000}
    assert team_rank([me, mate, enemy], me) == 2
    assert team_rank([me, {**mate, "actual_base_xp": None}, enemy], me) == 1  # falls back to rating
    assert team_rank([me, {"team": "friendly"}], me) is None
    assert team_rank([me, {**mate, "post_status": "diluted"}], me) is None


def test_diluted_rows_give_a_result_but_no_battle_stats() -> None:
    me = {"team": "friendly", "is_self": True, "post_status": "diluted", "actual_damage": 250_000}
    doc = {"id": "a", "started_at": 1, "outcome": "win", "match_group": "pvp", "summary": {}, "players": [me]}
    entry = recap_entry(doc, None)
    assert entry is not None and entry["damage"] is None and entry["team_rank"] is None
    assert recap_entry({**doc, "outcome": "unknown"}, None) is None
    assert recap_entry({**doc, "players": []}, None) is None


def test_recap_endpoint_is_owner_scoped(tmp_path: Path) -> None:
    client, container, dbm = _build_test_app(tmp_path)
    try:
        acc = container.accounts
        users = [
            acc.create_email_account(email=f"{n}@example.com", password_hash="h", display_name=n,
                                     is_approved=True, email_verified=True)
            for n in ("me", "other")
        ]
        for user, mid in zip(users, ("mine", "theirs"), strict=True):
            doc = _match(user.id, mid, started=NOW - 3600)
            doc["outcome"] = "win"
            acc.save_live_match(doc)
        assert client.get("/api/v1/radar/recap").status_code == 401
        headers = {"Authorization": f"Bearer {container.auth.issue_access_token(users[0])}"}
        body = client.get("/api/v1/radar/recap?days=90&tz=Asia/Shanghai", headers=headers)
        assert body.status_code == 200
        assert [m["id"] for d in body.json()["days"] for m in d["matches"]] == ["mine"]
        assert client.get("/api/v1/radar/recap?tz=Mars/Base", headers=headers).status_code == 422
        assert client.get("/api/v1/radar/recap?tz=../etc/passwd", headers=headers).status_code == 422
        assert client.get("/api/v1/radar/recap?days=0", headers=headers).status_code == 422
    finally:
        dbm.close()


def test_a_strong_player_winning_as_forecast_is_not_lucky() -> None:
    battles = [
        _entry(1_000_000 + i * 900, "win" if i < 60 else "loss", 0, win_probability=0.6) for i in range(100)
    ]
    luck = build_recap(battles, tz=UTC)["luck"]
    assert (luck["expected_wins"], luck["wins"], luck["sigma"], luck["net_room"]) == (60.0, 60, 0.0, 0)


def test_range_starts_at_a_full_local_day_across_dst() -> None:
    zone = ZoneInfo("America/New_York")
    noon = datetime(2026, 11, 3, 12, tzinfo=zone)  # clocks went back on November 1
    assert recap_start(noon, 7) == datetime(2026, 10, 28, 6, tzinfo=zone)
    assert recap_start(datetime(2026, 11, 3, 5, tzinfo=zone), 1) == datetime(2026, 11, 2, 6, tzinfo=zone)
    summer = int(datetime(2026, 7, 1, 6, 30, tzinfo=zone).timestamp())
    assert build_recap([_entry(summer, "win", 0)], tz=zone)["days"][0]["date"] == "2026-07-01"


def test_copies_of_one_battle_count_once() -> None:
    roster = [{"nickname": n, "ship_id": 1, "post_status": "pending"} for n in "ab"]
    exact = [{**p, "post_status": "exact"} for p in roster]
    first = {"id": "a", "realm": "na", "started_at": 1000, "players": roster, "coverage": {}}
    replay = {**first, "id": "b", "started_at": 1290, "players": exact,
              "coverage": {"result_source": "replay", "replay_arena_unique_id": 5}}
    rematch = {**replay, "id": "c", "started_at": 1900, "coverage": {"result_source": "replay", "replay_arena_unique_id": 6}}
    later = {**first, "id": "d", "started_at": 9000}
    assert sorted(m["id"] for m in drop_duplicate_battles([first, replay])) == ["b"]
    assert sorted(m["id"] for m in drop_duplicate_battles([replay, rematch])) == ["b", "c"]
    assert sorted(m["id"] for m in drop_duplicate_battles([first, later])) == ["a", "d"]


def test_division_size_separates_solo_from_unknown() -> None:
    rows = [{"account_db_id": i, "prebattle_id": pb} for i, pb in enumerate((9, 9, 9, 0, 0, None))]
    assert [division_size(rows, i) for i in (0, 3, 5, 99)] == [3, 1, None, None]


def test_recap_pages_through_long_histories_and_skips_other_modes(tmp_path: Path) -> None:
    client, container, dbm = _build_test_app(tmp_path)
    try:
        acc = container.accounts
        me = acc.create_email_account(email="me@example.com", password_hash="h", display_name="me",
                                      is_approved=True, email_verified=True)
        for i in range(105):
            acc.save_live_match(_match(me.id, f"m{i:03}", started=NOW - 3600 * (i + 1)))
        acc.save_live_match(_match(me.id, "ranked", started=NOW - 60) | {"match_group": "ranked"})
        acc.save_live_match(_match(me.id, "eu", started=NOW - 90, realm="eu"))
        acc.save_live_match(_match(me.id, "open", started=NOW - 30) | {"outcome": "unknown"})
        headers = {"Authorization": f"Bearer {container.auth.issue_access_token(me)}"}
        body = client.get("/api/v1/radar/recap?days=30&realm=na", headers=headers).json()
        assert body["totals"]["battles"] == 105
        assert client.get("/api/v1/radar/recap?days=30", headers=headers).json()["totals"]["battles"] == 106
    finally:
        dbm.close()


def test_copies_match_across_name_spelling_and_keep_the_forecast() -> None:
    def record(mid: str, name: str, estimate: Any) -> dict[str, Any]:
        return {
            "id": mid, "realm": "na", "started_at": 1000, "match_group": "pvp",
            "players": [{"nickname": name, "ship_id": 1, "post_status": "exact"}],
            "coverage": {"result_source": "replay", "replay_arena_unique_id": 5},
            "summary": {"win_estimate": estimate},
        }

    forecast = {"win_probability": 0.6, "room_score": 10}
    for pair in ([record("a", "Foe", None), record("b", "FOE", forecast)], [record("b", "FOE", forecast), record("a", "Foe", None)]):
        kept = drop_duplicate_battles(pair)
        assert [m["summary"]["win_estimate"] for m in kept] == [forecast]
    # The better record wins and takes over the forecast of the poorer one.
    better = record("c", "Foe", None)
    poorer = {**record("d", "foe ", forecast), "coverage": {}, "started_at": 1290}
    kept = drop_duplicate_battles([poorer, better])
    assert [(m["id"], m["summary"]["win_estimate"]) for m in kept] == [("c", forecast)]
    assert better["summary"]["win_estimate"] is None  # inputs stay untouched


def test_forecasts_from_later_stats_do_not_count() -> None:
    estimate = {"win_probability": 0.6, "room_score": 10}
    doc = {"id": "a", "realm": "na", "started_at": 1000, "outcome": "win", "match_group": "pvp",
           "summary": {"win_estimate": estimate}, "coverage": {"result_source": "replay"},
           "players": [{"nickname": "me", "ship_id": 1, "team": "friendly", "is_self": True, "post_status": "exact"}]}
    live, late = {**doc, "id": "live", "created_at": 1005}, {**doc, "id": "late", "created_at": 1000 + 5 * 3600}
    assert recap_entry(live, None)["win_probability"] == 0.6  # type: ignore[index]
    assert recap_entry(late, None)["win_probability"] is None  # type: ignore[index]
    # A live copy lends its forecast to a more complete one made later.
    poorer = {**live, "coverage": {}}
    kept = drop_duplicate_battles([late, poorer])
    assert [(m["id"], recap_entry(m, None)["win_probability"]) for m in kept] == [("late", 0.6)]  # type: ignore[index]
