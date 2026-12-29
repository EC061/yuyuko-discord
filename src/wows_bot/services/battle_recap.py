"""Day-by-day recap of an owner's recorded random or ranked battles: matchmaking luck against results."""

from __future__ import annotations

import math
from collections.abc import Callable
from datetime import datetime, time, timedelta, tzinfo
from typing import Any

from wows_bot.services.match_modes import is_ranked
from wows_bot.services.radar import match_roster_key, match_summary_for_client

# A day runs 06:00 to 06:00 local time, so a late session is not split at midnight.
DAY_START_HOUR = 6
# Room score at which matchmaking clearly favoured one side (win chance 70% / 30%).
CLEAR_ROOM_SCORE = 40
MIN_BATTLES_FOR_SIGMA = 10
# Copies of one battle can start minutes apart when recorded by different clients.
DUPLICATE_WINDOW_SECONDS = 1200
# Player stats fetched later than this may already include the battle itself and others after it.
MAX_FORECAST_DELAY_SECONDS = 1800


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


def _rank_by(field: str, team: list[dict[str, Any]], me: dict[str, Any]) -> int | None:
    values = [_number(p.get(field)) for p in team]
    mine = _number(me.get(field))
    if mine is None or any(v is None for v in values):
        return None
    return 1 + sum(1 for v in values if v is not None and v > mine)


def _exact_team(players: list[dict[str, Any]], me: dict[str, Any]) -> list[dict[str, Any]]:
    """The own team, or nothing unless every teammate has numbers from this one battle."""
    team = [p for p in players if p.get("team") == me.get("team")]
    return team if all(p.get("post_status") == "exact" for p in team) else []


def kept_star(match: dict[str, Any], me: dict[str, Any]) -> bool:
    """Lost a ranked battle but finished alone at the top of the team by base XP, which keeps the star.

    The rule of every league in the 2026 seasons. Only replays have base XP.
    """
    if not is_ranked(match.get("match_group")) or match.get("outcome") != "loss":
        return False
    team = _exact_team(match.get("players") or [], me)
    tied = [p for p in team if p.get("actual_base_xp") == me.get("actual_base_xp")]
    return _rank_by("actual_base_xp", team, me) == 1 and len(tied) == 1


def team_rank(players: list[dict[str, Any]], me: dict[str, Any]) -> int | None:
    """Own rank on the team by base XP, or by battle rating when XP is not known for everyone.

    None unless every teammate has numbers from this one battle (diluted rows average several).
    """
    team = _exact_team(players, me)
    if not team:
        return None
    return _rank_by("actual_base_xp", team, me) or _rank_by("actual_rating", team, me)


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
    if top:
        return "valiant"
    if favoured:
        return "throw"
    if uphill:
        return "doomed"
    return "rough" if bottom else "loss"


def _luck(entries: list[dict[str, Any]]) -> dict[str, Any]:
    """Matchmaking favourability, and forecast wins against actual wins of the same battles.

    Forecast wins use the full win chance, own strength included, so a strong player is not counted
    as lucky for winning as often as they should. The room scores leave own strength out.
    """
    rated = [
        e for e in entries
        if e["room_score"] is not None and e["win_probability"] is not None and e["outcome"] in ("win", "loss")
    ]
    if not rated:
        return {"battles": 0, "expected_wins": None, "wins": 0, "sigma": None, "net_room": None, "spread": None}
    chances = [e["win_probability"] for e in rated]
    wins = sum(1 for e in rated if e["outcome"] == "win")
    variance = sum(p * (1 - p) for p in chances)
    scores = [e["room_score"] for e in rated]
    return {
        "battles": len(rated),
        "expected_wins": round(sum(chances), 1),
        "wins": wins,
        # Short sessions say little either way, so no deviation is given for them.
        "sigma": (
            round((wins - sum(chances)) / math.sqrt(variance), 1)
            if len(rated) >= MIN_BATTLES_FOR_SIGMA and variance > 0
            else None
        ),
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


def pre_match_forecast(match: dict[str, Any]) -> dict[str, Any] | None:
    """The win estimate, if it was made from stats of that time (not for old replays opened later)."""
    created = match.get("created_at")
    if created is not None and int(created) - int(match["started_at"]) > MAX_FORECAST_DELAY_SECONDS:
        return None
    return match_summary_for_client(match).get("win_estimate")


def recap_start(now: datetime, days: int) -> datetime:
    """Start of the oldest of `days` local days, so no day is cut off. `now` carries the time zone."""
    today = (now - timedelta(hours=DAY_START_HOUR)).date()
    return datetime.combine(today - timedelta(days=days - 1), time(DAY_START_HOUR), tzinfo=now.tzinfo)


def drop_duplicate_battles(matches: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Keep one record per real battle: same arena, or same roster at nearly the same time.

    The most complete record is kept, and takes over a copy's forecast if it has none itself.
    """

    def completeness(m: dict[str, Any]) -> tuple[bool, int, bool]:
        exact = sum(1 for p in m.get("players") or [] if p.get("post_status") == "exact")
        return (m.get("coverage") or {}).get("result_source") == "replay", exact, pre_match_forecast(m) is not None

    kept: list[dict[str, Any]] = []
    by_arena: dict[tuple[Any, str], int] = {}
    by_roster: dict[str, list[int]] = {}
    for m in sorted(matches, key=completeness, reverse=True):
        arena = (m.get("coverage") or {}).get("replay_arena_unique_id")
        arena_key = (m.get("realm"), str(arena)) if arena else None
        roster = match_roster_key(m)
        copy_of = by_arena.get(arena_key) if arena_key else None
        if copy_of is None:
            for i in by_roster.get(roster, []):
                other_arena = (kept[i].get("coverage") or {}).get("replay_arena_unique_id")
                near = abs(int(kept[i]["started_at"]) - int(m["started_at"])) <= DUPLICATE_WINDOW_SECONDS
                if near and not (arena and other_arena):  # two known arenas are two battles
                    copy_of = i
                    break
        if copy_of is None:
            by_roster.setdefault(roster, []).append(len(kept))
            if arena_key:
                by_arena[arena_key] = len(kept)
            kept.append(m)
        elif pre_match_forecast(kept[copy_of]) is None and (found := pre_match_forecast(m)) is not None:
            best = kept[copy_of]
            kept[copy_of] = {
                **best,
                "created_at": m.get("created_at"),
                "summary": {**(best.get("summary") or {}), "win_estimate": found},
            }
    return kept


def recap_entry(match: dict[str, Any], division_size: int | None) -> dict[str, Any] | None:
    """Flat view of one finished battle for its owner; None without an own row or a known result."""
    players = match.get("players") or []
    me = next((p for p in players if p.get("is_self")), None)
    outcome = match.get("outcome")
    if me is None or outcome not in ("win", "loss", "draw"):
        return None
    estimate = pre_match_forecast(match) or {}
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
            "draw" if outcome == "draw"
            else "star_kept" if single and kept_star(match, me)
            else match_verdict(won=outcome == "win", room_score=room, rank=rank, team_size=team_size)
        ),
    }


def _group(entries: list[dict[str, Any]], key: Callable[[dict[str, Any]], Any]) -> dict[Any, list[dict[str, Any]]]:
    out: dict[Any, list[dict[str, Any]]] = {}
    for e in entries:
        out.setdefault(key(e), []).append(e)
    return out


def build_recap(entries: list[dict[str, Any]], *, tz: tzinfo) -> dict[str, Any]:
    """Totals plus one section per local day, newest day first and oldest battle first within a day."""

    def local_day(e: dict[str, Any]) -> str:
        return (datetime.fromtimestamp(e["started_at"], tz) - timedelta(hours=DAY_START_HOUR)).date().isoformat()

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
