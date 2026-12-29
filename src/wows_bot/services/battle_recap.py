"""Day-by-day recap of an owner's recorded random battles: matchmaking luck against actual results."""

from __future__ import annotations

import math
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from wows_bot.services.radar import match_summary_for_client

# A day runs 06:00 to 06:00 local time, so a late session is not split at midnight.
DAY_START_HOUR = 6
# Room score at which matchmaking clearly favoured one side (win chance 70% / 30%).
CLEAR_ROOM_SCORE = 40


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return float(value)


def _mean(values: list[float | None]) -> float | None:
    known = [v for v in values if v is not None]
    return sum(known) / len(known) if known else None


def _rounded(value: float | None, digits: int = 0) -> float | int | None:
    if value is None:
        return None
    return round(value, digits) if digits else int(round(value))


def team_rank(players: list[dict[str, Any]], me: dict[str, Any]) -> int | None:
    """Own rank on the team by base XP, or by battle rating when XP is not known for everyone."""
    team = [p for p in players if p.get("team") == me.get("team")]
    for field in ("actual_base_xp", "actual_rating"):
        values = [_number(p.get(field)) for p in team]
        mine = _number(me.get(field))
        if mine is not None and all(v is not None for v in values):
            return 1 + sum(1 for v in values if v is not None and v > mine)
    return None


def match_verdict(*, won: bool, room_score: int | None, rank: int | None, team_size: int) -> str:
    """One label per battle from the result, the matchmaking and the own rank."""
    favoured = room_score is not None and room_score >= CLEAR_ROOM_SCORE
    uphill = room_score is not None and room_score <= -CLEAR_ROOM_SCORE
    top = rank is not None and rank <= max(1, team_size // 4)
    bottom = rank is not None and rank > team_size - max(1, team_size // 4)
    if won:
        if uphill:
            return "miracle" if top else "comeback"
        if rank == 1:
            return "mvp"
        if top:
            return "feast"
        return "carried" if bottom else "win"
    if favoured:
        return "throw"
    if top:
        return "valiant"
    if uphill:
        return "doomed"
    return "rough" if bottom else "loss"


def _luck(entries: list[dict[str, Any]]) -> dict[str, Any]:
    """Expected wins from matchmaking alone, against actual wins of the same battles."""
    rated = [e for e in entries if e["room_score"] is not None and e["outcome"] in ("win", "loss")]
    if not rated:
        return {"battles": 0, "expected_wins": None, "wins": 0, "sigma": None, "net_room": None, "spread": None}
    chances = [(e["room_score"] + 100) / 200 for e in rated]
    wins = sum(1 for e in rated if e["outcome"] == "win")
    variance = sum(p * (1 - p) for p in chances)
    scores = [e["room_score"] for e in rated]
    return {
        "battles": len(rated),
        "expected_wins": round(sum(chances), 1),
        "wins": wins,
        # Below five battles the spread is mostly noise.
        "sigma": round((wins - sum(chances)) / math.sqrt(variance), 1) if len(rated) >= 5 and variance > 0 else None,
        "net_room": _rounded(_mean([float(s) for s in scores])),
        "spread": _rounded(_mean([float(abs(s)) for s in scores])),
        "uphill": sum(1 for s in scores if s <= -CLEAR_ROOM_SCORE),
        "uphill_wins": sum(1 for e in rated if e["room_score"] <= -CLEAR_ROOM_SCORE and e["outcome"] == "win"),
        "favoured": sum(1 for s in scores if s >= CLEAR_ROOM_SCORE),
        "favoured_losses": sum(1 for e in rated if e["room_score"] >= CLEAR_ROOM_SCORE and e["outcome"] == "loss"),
    }


def _aggregate(entries: list[dict[str, Any]]) -> dict[str, Any]:
    decided = [e for e in entries if e["outcome"] in ("win", "loss", "draw")]
    wins = sum(1 for e in decided if e["outcome"] == "win")
    survived = [e["survived"] for e in entries if e["survived"] is not None]
    return {
        "battles": len(entries),
        "wins": wins,
        "win_rate": round(100 * wins / len(decided), 1) if decided else None,
        "avg_damage": _rounded(_mean([e["damage"] for e in entries])),
        "avg_frags": _rounded(_mean([e["frags"] for e in entries]), 2),
        "avg_base_xp": _rounded(_mean([e["base_xp"] for e in entries])),
        "avg_pr": _rounded(_mean([e["pr"] for e in entries])),
        "avg_rating": _rounded(_mean([e["rating"] for e in entries]), 2),
        "survival_rate": round(100 * sum(survived) / len(survived), 1) if survived else None,
    }


def recap_entry(match: dict[str, Any], division_size: int | None) -> dict[str, Any] | None:
    """Flat view of one finished battle for its owner; None without an own row or a known result."""
    players = match.get("players") or []
    me = next((p for p in players if p.get("is_self")), None)
    outcome = match.get("outcome")
    if me is None or outcome not in ("win", "loss", "draw"):
        return None
    estimate = match_summary_for_client(match).get("win_estimate") or {}
    room = estimate.get("room_score")
    single = me.get("post_status") == "exact"  # diluted rows average several battles
    rank = team_rank(players, me) if single else None
    team_size = sum(1 for p in players if p.get("team") == me.get("team"))
    survived = me.get("actual_survived")
    return {
        "id": match["id"],
        "started_at": int(match["started_at"]),
        "outcome": outcome,
        "ship_id": int(me.get("ship_id") or 0),
        "ship_tier": int(me.get("ship_tier") or 0),
        "ship_name_zh": str(me.get("ship_name_zh") or ""),
        "ship_name_en": str(me.get("ship_name_en") or ""),
        "room_score": room,
        "win_probability": estimate.get("win_probability"),
        "damage": _number(me.get("actual_damage")) if single else None,
        "frags": _number(me.get("actual_frags")) if single else None,
        "base_xp": _number(me.get("actual_base_xp")) if single else None,
        "pr": _number(me.get("actual_classic_pr")) if single else None,
        "rating": _number(me.get("actual_rating")) if single else None,
        "survived": survived if single and isinstance(survived, bool) else None,
        "team_rank": rank,
        "division_size": division_size,
        "verdict": (
            match_verdict(won=outcome == "win", room_score=room, rank=rank, team_size=team_size)
            if outcome != "draw"
            else "draw"
        ),
    }


def _group(entries: list[dict[str, Any]], key: Callable[[dict[str, Any]], Any]) -> dict[Any, list[dict[str, Any]]]:
    out: dict[Any, list[dict[str, Any]]] = {}
    for e in entries:
        out.setdefault(key(e), []).append(e)
    return out


def build_recap(entries: list[dict[str, Any]], *, tz_offset_minutes: int) -> dict[str, Any]:
    """Totals plus one section per local day, newest day first and oldest battle first within a day."""
    shift = timedelta(minutes=tz_offset_minutes) - timedelta(hours=DAY_START_HOUR)

    def local_day(e: dict[str, Any]) -> str:
        return (datetime.fromtimestamp(e["started_at"], UTC) + shift).date().isoformat()

    ordered = sorted(entries, key=lambda e: (e["started_at"], e["id"]))
    days = []
    for date, battles in sorted(_group(ordered, local_day).items(), reverse=True):
        ships = [
            {k: group[0][k] for k in ("ship_id", "ship_tier", "ship_name_zh", "ship_name_en")} | _aggregate(group)
            for group in _group(battles, lambda e: e["ship_id"]).values()
        ]
        by_division = _group([b for b in battles if b["division_size"]], lambda e: e["division_size"])
        days.append(
            {
                "date": date,
                "totals": _aggregate(battles),
                "luck": _luck(battles),
                "divisions": [{"size": size, **_aggregate(group)} for size, group in sorted(by_division.items())],
                "ships": sorted(ships, key=lambda s: (-s["battles"], -(s["avg_pr"] or 0))),
                "matches": battles,
            }
        )
    return {"totals": _aggregate(ordered), "luck": _luck(ordered), "days": days}
