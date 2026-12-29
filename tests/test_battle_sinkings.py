from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from wows_bot.api.routes_radar import _battle_sinkings


def _sinkings(results: Any, arena: Any = "77") -> Any:
    container = SimpleNamespace(accounts=SimpleNamespace(get_replay_results=lambda key, arena_id: results))
    match = {"realm": "na", "players": [], "coverage": {"replay_arena_unique_id": arena}}
    return _battle_sinkings(container, match)  # type: ignore[arg-type]


def test_sinkings_come_in_order_with_both_accounts() -> None:
    feed = [
        {"t": 300, "victim_account_db_id": 2, "killer_db_id": None, "weapon": "FIRE"},
        {"t": 135, "victim_account_db_id": 1, "killer_db_id": 9, "weapon": "AP_SHELL"},
    ]
    assert _sinkings({"kill_feed": feed}) == [
        {"t": 135, "victim_account_id": 1, "killer_account_id": 9},
        {"t": 300, "victim_account_id": 2, "killer_account_id": None},
    ]


@pytest.mark.parametrize("results", [None, {}, {"kill_feed": None}, {"kill_feed": []}])
def test_unknown_sinkings_are_none(results: Any) -> None:
    assert _sinkings(results) is None


def test_no_replay_means_no_lookup() -> None:
    assert _sinkings({"kill_feed": [{"t": 1}]}, arena=None) is None
