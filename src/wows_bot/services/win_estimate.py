"""Pre-match win estimate for random and ranked battles, built only from public career stats.

Every player gets a strength `theta` on the logit(win rate) scale, where 0 is an average player.
In random battles a career win rate already measures how much one player moves a 12v12, so the team
gap is the sum of friendly thetas minus the sum of enemy thetas, times one fitted slope.

Constants were fitted on 124 distinct production battles (2026-11-29 to 2026-12-26) and checked with
expanding time-ordered validation. Refit them when a few hundred more battles are available, ideally
from more owners: five accounts contributed the whole sample.

Ranked battles use the same slope with a strength that also counts the player's ranked record. No
ranked battle was recorded when this was fitted, so it rests on public profiles instead: the results of
1,090 players in ranked season 1032 (68,636 battles), predicted from their current random stats and the
ranked record before that season. Drawing random 7v7 teams from the players of each league, a slope of 1.3
gives back the effect one player had on their own win rate. That is a provisional value: check the
calibration again once a few hundred distinct ranked battles are recorded.
"""

from __future__ import annotations

import math
from typing import Any

from wows_bot.services.match_modes import is_random, is_ranked

WIN_ESTIMATE_MODEL_VERSION = "we1"
RANKED_WIN_ESTIMATE_MODEL_VERSION = "wr1"

# Career win rate, shrunk toward a slightly below-average newcomer.
WR_PRIOR_BATTLES = 200.0
WR_PRIOR = 0.48
# logit(win rate) implied by PR, fitted on 1,980 players with 1,000+ battles (r = 0.90).
PR_LOGIT_AT_1100 = -0.0028
PR_LOGIT_PER_POINT = 0.00042
PR_BOUNDS = (300.0, 2600.0)
# Mean logit(win rate) of those players: the zero point of theta.
MEAN_LOGIT_WR = 0.0415
# Team gap (sum of thetas) -> match logit.
TEAM_SLOPE = 1.3
# The live model in the desktop client (liveWin.ts) uses the same slope and limit, so that a battle starts
# at its forecast. Change them together.
MAX_LOGIT = 3.0
# Mean (damage / ship expected damage) by strength: 0.975 + 1.34 * theta.
DAMAGE_RATIO_AVERAGE = 0.975
DAMAGE_RATIO_PER_THETA = 1.34
# The same in ranked, from the per-ship ranked averages of 350 players.
RANKED_DAMAGE_RATIO_AVERAGE = 1.03
RANKED_DAMAGE_RATIO_PER_THETA = 0.83
# Ranked record against the win rate expected from random battles: battles of prior, and its share in the strength.
RANKED_PRIOR_BATTLES = 150.0
RANKED_RECORD_WEIGHT = 2 / 3
# Above this ratio the goal asks for more than 99% of players average (theta 0.5), and above the
# second one for more than 99% of single battles reach. The goal is still given, but labelled.
STRETCH_DAMAGE_RATIO = 1.65
RANKED_STRETCH_DAMAGE_RATIO = 1.45
OUT_OF_REACH_DAMAGE_RATIO = 3.15

MIN_KNOWN_PER_TEAM = 8
# Ranked teams have changed between 5 and 7 players over the seasons.
MIN_KNOWN_SHARE_RANKED = 2 / 3
MIN_RANKED_TEAM_SIZE = 3


def _finite(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    out = float(value)
    return out if math.isfinite(out) else None


def _logit(p: float) -> float:
    return math.log(p / (1.0 - p))


def _sigmoid(z: float) -> float:
    return 1.0 / (1.0 + math.exp(-z))


def _win_probability(gap: float) -> float:
    return _sigmoid(max(-MAX_LOGIT, min(MAX_LOGIT, TEAM_SLOPE * gap)))


def player_strength(player: dict[str, Any]) -> float | None:
    """Strength on the logit(win rate) scale relative to an average player; None when unknown.

    `ranked_battles` and `ranked_wr` are only stored for players of ranked matches.
    """
    if player.get("hidden_profile"):
        return None
    battles = _finite(player.get("account_battles"))
    win_rate = _finite(player.get("account_wr"))
    if battles is None or battles <= 0 or win_rate is None:
        return None
    shrunk = (win_rate / 100.0 * battles + WR_PRIOR * WR_PRIOR_BATTLES) / (battles + WR_PRIOR_BATTLES)
    strength = _logit(max(0.25, min(0.80, shrunk)))
    pr = _finite(player.get("account_pr"))
    if pr is not None and pr > 0:
        bounded = max(PR_BOUNDS[0], min(PR_BOUNDS[1], pr))
        strength = 0.5 * strength + 0.5 * (PR_LOGIT_AT_1100 + PR_LOGIT_PER_POINT * (bounded - 1100.0))
    return strength - MEAN_LOGIT_WR + _ranked_record_bonus(player, strength)


def _ranked_record_bonus(player: dict[str, Any], expected_logit: float) -> float:
    """How much better or worse than expected from random battles the player does in ranked."""
    battles = _finite(player.get("ranked_battles"))
    win_rate = _finite(player.get("ranked_wr"))
    if battles is None or battles <= 0 or win_rate is None:
        return 0.0
    prior = _sigmoid(expected_logit) * RANKED_PRIOR_BATTLES
    shrunk = (win_rate / 100.0 * battles + prior) / (battles + RANKED_PRIOR_BATTLES)
    return RANKED_RECORD_WEIGHT * (_logit(max(0.2, min(0.85, shrunk))) - expected_logit)


def _damage_goal(
    me: dict[str, Any], theta: float, win_probability: float, gap: float, *, ranked: bool
) -> tuple[str, float | None, int | None]:
    """Own damage that lifts the estimate to 50% (or to 75% once already ahead).

    This is a skill equivalent: the average damage of a player strong enough to move the match that
    far. Damage in one battle also depends on its length and result, so it is a goal, not a promise.
    """
    if win_probability >= 0.75:
        return "favoured", None, None
    target = 0.5 if win_probability < 0.5 else 0.75
    breakdown = me.get("predicted_breakdown")
    if not isinstance(breakdown, dict):
        return "unavailable", target, None
    expected = _finite(breakdown.get("expected_damage"))
    if expected is None or expected <= 0 or breakdown.get("expected_source") == "prior_fallback":
        return "unavailable", target, None
    needed_theta = theta + _logit(target) / TEAM_SLOPE - gap
    average, per_theta, stretch = (
        (RANKED_DAMAGE_RATIO_AVERAGE, RANKED_DAMAGE_RATIO_PER_THETA, RANKED_STRETCH_DAMAGE_RATIO)
        if ranked
        else (DAMAGE_RATIO_AVERAGE, DAMAGE_RATIO_PER_THETA, STRETCH_DAMAGE_RATIO)
    )
    ratio = max(0.0, average + per_theta * needed_theta)
    if ratio > OUT_OF_REACH_DAMAGE_RATIO:
        state = "out_of_reach"
    elif ratio > stretch:
        state = "stretch"
    else:
        state = "needed"
    return state, target, int(round(ratio * expected, -3))


def estimate_match(players: list[dict[str, Any]], *, match_group: str) -> dict[str, Any] | None:
    """Pre-match estimate from the friendly side, or None when the battle cannot be estimated.

    `room_score` rates the matchmaking alone (own strength replaced by an average player), while
    `win_probability` includes it, so `self_contribution` is the difference the player makes.
    """
    ranked = is_ranked(match_group)
    if not ranked and not is_random(match_group):
        return None
    teams = {side: [p for p in players if p.get("team") == side] for side in ("friendly", "enemy")}
    if len(teams["friendly"]) != len(teams["enemy"]):
        return None
    if any(p.get("is_bot") for p in players):
        return None
    team_size = len(teams["friendly"])
    if ranked and team_size < MIN_RANKED_TEAM_SIZE:
        return None
    min_known = math.ceil(team_size * MIN_KNOWN_SHARE_RANKED) if ranked else MIN_KNOWN_PER_TEAM

    gap = 0.0
    unknown = 0
    for side, sign in (("friendly", 1.0), ("enemy", -1.0)):
        strengths = [player_strength(p) for p in teams[side]]
        known = [s for s in strengths if s is not None]
        if len(known) < min_known:
            return None
        unknown += len(strengths) - len(known)
        gap += sign * sum(known)

    preliminary = any(
        not p.get("hidden_profile") and p.get("predicted_tier") == "pending" for p in players
    )
    win_probability = _win_probability(gap)
    me = next((p for p in teams["friendly"] if p.get("is_self")), None)
    theta = player_strength(me) if me is not None else None
    room_probability = _win_probability(gap - (theta or 0.0))
    state, target, goal = "unavailable", None, None
    if me is not None and theta is not None and not preliminary:
        state, target, goal = _damage_goal(me, theta, win_probability, gap, ranked=ranked)
    return {
        "model_version": RANKED_WIN_ESTIMATE_MODEL_VERSION if ranked else WIN_ESTIMATE_MODEL_VERSION,
        "preliminary": preliminary,
        "win_probability": round(win_probability, 4),
        "room_score": int(round(200.0 * room_probability - 100.0)),
        "self_contribution": (
            round(100.0 * (win_probability - room_probability), 1) if theta is not None else None
        ),
        "damage_state": state,
        "damage_target": target,
        "damage_goal": goal,
        "unknown_count": unknown,
    }
