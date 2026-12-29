from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from test_accounts_and_api import _build_test_app
from test_admin_console import NOW, _match

from wows_bot.services.battle_recap import build_recap, match_verdict, recap_entry, team_rank


def _entry(started_at: int, outcome: str, room: int | None, **extra: Any) -> dict[str, Any]:
    return {
        "id": f"m{started_at}", "started_at": started_at, "outcome": outcome, "ship_id": 1, "ship_tier": 10,
        "ship_name_zh": "大和", "ship_name_en": "Yamato", "room_score": room, "win_probability": None,
        "damage": 100_000.0, "frags": 1.0, "base_xp": 1500.0, "pr": 1600.0, "rating": 6.0, "survived": True,
        "team_rank": 3, "division_size": 1, "verdict": "win", **extra,
    }


@pytest.mark.parametrize(
    ("won", "room", "rank", "verdict"),
    [
        (True, -80, 2, "miracle"), (True, -80, 8, "comeback"), (True, 0, 1, "mvp"), (True, 0, 3, "feast"),
        (True, 60, 11, "carried"), (True, 0, 6, "win"), (True, None, None, "win"),
        (False, 60, 1, "throw"), (False, -80, 2, "valiant"), (False, -80, 6, "doomed"),
        (False, 0, 12, "rough"), (False, 0, 6, "loss"), (False, None, None, "loss"),
    ],
)
def test_match_verdict(won: bool, room: int | None, rank: int | None, verdict: str) -> None:
    assert match_verdict(won=won, room_score=room, rank=rank, team_size=12) == verdict


def test_luck_compares_matchmaking_with_results() -> None:
    battles = [_entry(1_000_000 + i * 900, "win", -60) for i in range(5)] + [_entry(1_010_000, "loss", 60)]
    luck = build_recap(battles, tz_offset_minutes=0)["luck"]
    assert (luck["expected_wins"], luck["wins"], luck["battles"]) == (1.8, 5, 6)
    assert luck["sigma"] > 2
    assert (luck["uphill"], luck["uphill_wins"], luck["favoured"], luck["favoured_losses"]) == (5, 5, 1, 1)
    assert (luck["net_room"], luck["spread"]) == (-40, 60)


def test_unrated_and_drawn_battles_stay_out_of_luck_but_count_as_played() -> None:
    recap = build_recap([_entry(1_000_000, "win", None), _entry(1_000_900, "draw", 10)], tz_offset_minutes=0)
    assert recap["totals"]["battles"] == 2
    assert recap["luck"]["battles"] == 0 and recap["luck"]["expected_wins"] is None
    assert build_recap([], tz_offset_minutes=0) == {
        "totals": recap["totals"] | {k: None for k in recap["totals"]} | {"battles": 0, "wins": 0},
        "luck": recap["luck"], "days": [],
    }


def test_days_start_at_six_local_time() -> None:
    day = 1_767_225_600  # 2026-01-01T00:00:00Z
    battles = [_entry(day + h * 3600, "win", 0) for h in (5, 6, 29)]  # 05:00, 06:00, 05:00 next day
    dates = [(d["date"], len(d["matches"])) for d in build_recap(battles, tz_offset_minutes=0)["days"]]
    assert dates == [("2026-01-01", 2), ("2025-12-31", 1)]
    # Two hours east, 05:00Z is already 07:00.
    assert build_recap(battles, tz_offset_minutes=120)["days"][-1]["date"] == "2026-01-01"


def test_splits_by_division_and_ship() -> None:
    battles = [
        _entry(1_000_000, "win", 0, division_size=1), _entry(1_000_900, "loss", 0, division_size=3),
        _entry(1_001_800, "win", 0, division_size=None, ship_id=2), _entry(1_002_700, "win", 0, division_size=3),
    ]
    day = build_recap(battles, tz_offset_minutes=0)["days"][0]
    assert [(d["size"], d["battles"], d["win_rate"]) for d in day["divisions"]] == [(1, 1, 100.0), (3, 2, 50.0)]
    assert [(s["ship_id"], s["battles"]) for s in day["ships"]] == [(1, 3), (2, 1)]


def test_team_rank_needs_the_whole_team() -> None:
    me = {"team": "friendly", "actual_base_xp": 900, "actual_rating": 5.0}
    mate = {"team": "friendly", "actual_base_xp": 1200, "actual_rating": 4.0}
    enemy = {"team": "enemy", "actual_base_xp": 3000}
    assert team_rank([me, mate, enemy], me) == 2
    assert team_rank([me, {**mate, "actual_base_xp": None}, enemy], me) == 1  # falls back to rating
    assert team_rank([me, {"team": "friendly"}], me) is None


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
        body = client.get("/api/v1/radar/recap?days=90&tz_offset_minutes=480", headers=headers)
        assert body.status_code == 200
        assert [m["id"] for d in body.json()["days"] for m in d["matches"]] == ["mine"]
        assert client.get("/api/v1/radar/recap?days=0", headers=headers).status_code == 422
    finally:
        dbm.close()
