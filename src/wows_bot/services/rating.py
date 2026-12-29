"""Calibrated 0.0-10.0 Predicted & Actual Performance Rating Engine (model v1 + v2 Impact PR).

Both Predicted (pre-match historic) and Actual (post-game single-battle) ratings share
one unified absolute 0-10 scale anchored to existing PR/WR color tiers in `pr.py`:
- Raw WG `xp` is intentionally excluded from scoring because WG includes Premium (+65%).
- Missing expected values fall back to tier+class medians (confidence='low'), never 0.
- Hidden profiles stay out of observed distributions and are disclosed explicitly.
- Single-battle delta badges enforce a +/- 1.5 dead zone and are gated on `exact` rows.
"""

from __future__ import annotations

import math
from dataclasses import replace
from statistics import median
from typing import Any

from wows_bot.db.repository import ShipMeta
from wows_bot.services.pr import (
    ExpectedShipValues,
    calculate_pr_single_ship,
    impact_pr_from_composite,
)

# Stamped on stored match docs; flips to v2 together with the radar wiring (Wave 2).
RATING_MODEL_VERSION = "v1"
RATING_V2_MODEL_VERSION = "v2"

# Measured on production replays (2026-12): first battles in a ship scored 0.73 +/- 0.16 below the
# prediction (0.53 after controlling for it), and hidden profiles averaged 4.61 +/- 0.15.
FIRST_BATTLE_IN_SHIP_ADJUSTMENT = -0.5
HIDDEN_PROFILE_RATING_PRIOR = 4.7
UNKNOWN_RATING_PRIOR = 5.0

EXPECTED_SOURCE_EXACT = "wows_numbers_exact"
EXPECTED_SOURCE_TIER_CLASS = "tier_class_median"
EXPECTED_SOURCE_PRIOR = "prior_fallback"

# Piecewise-linear anchors matching PR_THRESHOLDS & win_rate_color in pr.py
_PR_ANCHORS: tuple[tuple[float, float], ...] = (
    (0.0, 0.5),
    (400.0, 1.5),
    (750.0, 3.0),
    (1100.0, 5.0),
    (1350.0, 6.0),
    (1550.0, 7.0),
    (1750.0, 8.0),
    (2100.0, 9.0),
    (2450.0, 9.6),
    (3000.0, 10.0),
)

_WR_ANCHORS: tuple[tuple[float, float], ...] = (
    (35.0, 0.5),
    (43.0, 2.0),
    (47.0, 3.0),
    (49.0, 5.0),
    (52.0, 6.0),
    (54.0, 7.0),
    (56.0, 8.0),
    (60.0, 9.0),
    (65.0, 9.7),
    (72.0, 10.0),
)

# Combat ratio (composite expected multiplier) -> 0..10 anchors
# 1.0 = expected average (~5.0), 1.4 = strong (~7.5), 1.9+ = unicum/MVP (~9.5+)
_COMBAT_RATIO_ANCHORS: tuple[tuple[float, float], ...] = (
    (0.0, 0.4),
    (0.35, 1.8),
    (0.65, 3.2),
    (1.00, 5.0),
    (1.22, 6.3),
    (1.45, 7.6),
    (1.75, 8.8),
    (2.15, 9.6),
    (2.60, 10.0),
)

# Rating tier colors (aligned with pr.py & ApeRadar visual tiers)
RATING_TIERS: tuple[tuple[float, str, str], ...] = (
    (9.5, "super_unicum", "#8b0dc5"),
    (8.5, "unicum", "#b832e6"),
    (7.5, "great", "#00a699"),
    (6.5, "very_good", "#2b7a0b"),
    (5.5, "good", "#42a800"),
    (4.5, "average", "#d48b00"),
    (3.0, "below_avg", "#ea580c"),
    (0.0, "bad", "#dc2626"),
)

# Built-in tier-10 utility priors (scaled smoothly by tier/10) when population baseline has few samples
_CLASS_T10_UTILITY_PRIORS: dict[str, dict[str, float]] = {
    "Destroyer": {"spotting": 45000.0, "potential": 550000.0, "planes": 3.0},
    "Cruiser": {"spotting": 26000.0, "potential": 1050000.0, "planes": 8.0},
    "Battleship": {"spotting": 18000.0, "potential": 1550000.0, "planes": 6.0},
    "AirCarrier": {"spotting": 85000.0, "potential": 250000.0, "planes": 16.0},
    "Submarine": {"spotting": 40000.0, "potential": 350000.0, "planes": 0.5},
}

# Built-in fallback expected damage/frags at tier 10 if expected_map has no class+tier median
_CLASS_T10_EXPECTED_FALLBACK: dict[str, tuple[float, float]] = {
    "Destroyer": (42000.0, 0.72),
    "Cruiser": (65000.0, 0.76),
    "Battleship": (86000.0, 0.80),
    "AirCarrier": (82000.0, 0.85),
    "Submarine": (38000.0, 0.68),
}

# Class-specific combat weights (damage, frags, spotting, potential, planes)
_CLASS_WEIGHTS: dict[str, tuple[float, float, float, float, float]] = {
    "Destroyer": (0.42, 0.30, 0.22, 0.04, 0.02),
    "Cruiser": (0.48, 0.28, 0.10, 0.08, 0.06),
    "Battleship": (0.54, 0.24, 0.04, 0.16, 0.02),
    "AirCarrier": (0.46, 0.24, 0.18, 0.00, 0.12),
    "Submarine": (0.44, 0.30, 0.22, 0.04, 0.00),
}


def _piecewise_linear(x: float, anchors: tuple[tuple[float, float], ...]) -> float:
    if x <= anchors[0][0]:
        return anchors[0][1]
    if x >= anchors[-1][0]:
        return anchors[-1][1]
    for (x0, y0), (x1, y1) in zip(anchors, anchors[1:], strict=False):
        if x0 <= x <= x1:
            t = (x - x0) / max(1e-9, x1 - x0)
            return y0 + t * (y1 - y0)
    return anchors[-1][1]


def classify_rating(score: float | None) -> tuple[str, str]:
    if score is None:
        return "hidden", "#64748b"
    clamped = max(0.0, min(10.0, score))
    for threshold, key, color in RATING_TIERS:
        if clamped >= threshold:
            return key, color
    return "bad", "#dc2626"


def pr_to_rating(pr_value: float) -> float:
    if pr_value <= 0:
        return 5.0
    return round(max(0.0, min(10.0, _piecewise_linear(pr_value, _PR_ANCHORS))), 2)


def wr_to_rating(win_rate_pct: float) -> float:
    return round(max(0.0, min(10.0, _piecewise_linear(win_rate_pct, _WR_ANCHORS))), 2)


def resolve_expected_values(
    ship_id: int,
    *,
    tier: int,
    ship_type: str,
    expected_map: dict[int, ExpectedShipValues],
    ships_meta: dict[int, ShipMeta],
) -> tuple[ExpectedShipValues, bool]:
    """Return (ExpectedShipValues, is_fallback). Never returns 0 expected damage/frags."""
    expected, source = resolve_expected_values_detailed(
        ship_id, tier=tier, ship_type=ship_type, expected_map=expected_map, ships_meta=ships_meta
    )
    return expected, source != EXPECTED_SOURCE_EXACT


def _is_valid_expected(ev: ExpectedShipValues | None) -> bool:
    return (
        ev is not None
        and math.isfinite(ev.average_damage)
        and math.isfinite(ev.average_frags)
        and math.isfinite(ev.win_rate)
        and ev.average_damage >= 1.0
        and ev.average_frags >= 0.01
        and 0.0 < ev.win_rate <= 100.0
    )


def resolve_expected_values_detailed(
    ship_id: int,
    *,
    tier: int,
    ship_type: str,
    expected_map: dict[int, ExpectedShipValues],
    ships_meta: dict[int, ShipMeta],
) -> tuple[ExpectedShipValues, str]:
    """Return (ExpectedShipValues, source); source is one of the EXPECTED_SOURCE_* constants."""
    exact = expected_map.get(ship_id)
    if _is_valid_expected(exact):
        return exact, EXPECTED_SOURCE_EXACT

    # Fallback 1: median across ships of the same (tier, ship_type)
    same_ct: list[ExpectedShipValues] = []
    same_t: list[ExpectedShipValues] = []
    for sid, ev in expected_map.items():
        if not _is_valid_expected(ev):
            continue
        meta = ships_meta.get(sid)
        if not meta:
            continue
        if tier > 0 and meta.tier == tier:
            same_t.append(ev)
            if ship_type and meta.ship_type == ship_type:
                same_ct.append(ev)

    pool = same_ct or same_t
    if pool:
        return (
            ExpectedShipValues(
                ship_id=ship_id,
                average_damage=float(median([e.average_damage for e in pool])),
                average_frags=float(median([e.average_frags for e in pool])),
                win_rate=float(median([e.win_rate for e in pool])),
            ),
            EXPECTED_SOURCE_TIER_CLASS,
        )

    # Fallback 2: scaled tier-class prior
    base_dmg, base_frags = _CLASS_T10_EXPECTED_FALLBACK.get(ship_type, (60000.0, 0.75))
    scale = max(0.25, min(1.25, (tier if tier > 0 else 8) / 10.0))
    return (
        ExpectedShipValues(
            ship_id=ship_id,
            average_damage=base_dmg * (scale**1.35),
            average_frags=max(0.45, base_frags * (0.75 + 0.25 * scale)),
            win_rate=50.0,
        ),
        EXPECTED_SOURCE_PRIOR,
    )


def _utility_baselines(
    ship_id: int,
    *,
    tier: int,
    ship_type: str,
    population_baselines: dict[int, dict[str, float]] | None,
) -> dict[str, float]:
    priors = _CLASS_T10_UTILITY_PRIORS.get(ship_type, _CLASS_T10_UTILITY_PRIORS["Cruiser"])
    scale = max(0.25, min(1.2, (tier if tier > 0 else 8) / 10.0))
    prior_spot = max(5000.0, priors["spotting"] * (scale**1.2))
    prior_pot = max(120000.0, priors["potential"] * (scale**1.25))
    prior_planes = max(1.0, priors["planes"] * scale)

    pop = (population_baselines or {}).get(ship_id)
    if not pop or pop.get("sample_players", 0.0) < 5:
        return {"spotting": prior_spot, "potential": prior_pot, "planes": prior_planes}

    w = min(0.85, float(pop["sample_players"]) / (float(pop["sample_players"]) + 20.0))
    return {
        "spotting": max(4000.0, w * float(pop["avg_spotting"]) + (1 - w) * prior_spot),
        "potential": max(100000.0, w * float(pop["avg_potential"]) + (1 - w) * prior_pot),
        "planes": max(0.8, w * float(pop["avg_planes"]) + (1 - w) * prior_planes),
    }


def score_combat_performance(
    *,
    ship_id: int,
    tier: int,
    ship_type: str,
    avg_damage: float,
    avg_frags: float,
    avg_spotting: float,
    avg_potential: float,
    avg_planes: float,
    expected: ExpectedShipValues,
    population_baselines: dict[int, dict[str, float]] | None = None,
    win_adjustment: float = 0.0,
    has_utility_data: bool = True,
) -> tuple[float, dict[str, float]]:
    """Compute absolute 0.0-10.0 combat performance score (Premium-XP invariant).

    Works identically for both career per-battle averages and single-battle stats.
    """
    w_dmg, w_frags, w_spot, w_pot, w_planes = _CLASS_WEIGHTS.get(
        ship_type, _CLASS_WEIGHTS["Cruiser"]
    )
    util = _utility_baselines(
        ship_id, tier=tier, ship_type=ship_type, population_baselines=population_baselines
    )

    # Capped / soft-compressed ratios to protect against single-battle extreme tails
    r_dmg = min(3.0, max(0.0, avg_damage / max(1.0, expected.average_damage)))
    raw_frags = max(0.0, avg_frags / max(0.15, expected.average_frags))
    r_frags = min(2.6, math.log1p(raw_frags) / math.log1p(1.0))

    r_spot = min(2.5, max(0.0, avg_spotting / util["spotting"])) if w_spot > 0 else 1.0
    r_pot = min(2.5, max(0.0, avg_potential / util["potential"])) if w_pot > 0 else 1.0
    r_planes = min(2.5, max(0.0, avg_planes / util["planes"])) if w_planes > 0 else 1.0

    # Only fall back to damage+frags reweighting when utility fields are genuinely unavailable,
    # NOT when a player had a real 0-spotting / 0-potential battle.
    if not has_utility_data:
        df_sum = w_dmg + w_frags
        composite = (w_dmg / df_sum) * r_dmg + (w_frags / df_sum) * r_frags
    else:
        composite = (
            w_dmg * r_dmg
            + w_frags * r_frags
            + w_spot * r_spot
            + w_pot * r_pot
            + w_planes * r_planes
        )

    base_score = _piecewise_linear(composite, _COMBAT_RATIO_ANCHORS)
    final_score = max(0.0, min(10.0, base_score + win_adjustment))
    breakdown = {
        "damage_ratio": round(r_dmg, 2),
        "frags_ratio": round(r_frags, 2),
        "spotting_ratio": round(r_spot, 2),
        "potential_ratio": round(r_pot, 2),
        "planes_ratio": round(r_planes, 2),
        "composite_ratio": round(composite, 3),
        "win_adjustment": round(win_adjustment, 2),
    }
    return round(final_score, 2), breakdown


def compute_weighted_wr(
    *,
    account_battles: int,
    account_wr: float,
    ship_battles: int,
    ship_wr: float,
    class_tier_battles: int = 0,
    class_tier_wr: float | None = None,
) -> float:
    """Empirical-Bayes smoothed effective win rate (`加权`) resisting tiny-sample noise."""
    if account_battles <= 0 and ship_battles <= 0:
        return 0.0
    prior_wr = account_wr if account_battles > 0 else 50.0
    if class_tier_wr is not None and class_tier_battles >= 15:
        w_ct = min(0.30, class_tier_battles / (class_tier_battles + 80.0))
        prior_wr = (1.0 - w_ct) * prior_wr + w_ct * class_tier_wr

    if ship_battles <= 0:
        return round(prior_wr, 2)
    w_ship = min(0.55, ship_battles / (ship_battles + 40.0))
    return round((1.0 - w_ship) * prior_wr + w_ship * ship_wr, 2)


def predict_player_rating(
    *,
    ship_id: int,
    tier: int,
    ship_type: str,
    hidden_profile: bool,
    account_battles: int,
    account_wr: float,
    account_pr: float,
    ship_stats: dict[str, Any] | None,
    class_tier_stats: dict[str, Any] | None,
    expected_map: dict[int, ExpectedShipValues],
    ships_meta: dict[int, ShipMeta],
    population_baselines: dict[int, dict[str, float]] | None = None,
    recent_pr_delta: float | None = None,
    recent_battles: int = 0,
    first_battle_in_ship: bool = False,
) -> dict[str, Any]:
    """Predict a player's 0.0-10.0 performance in this ship based on historic data.

    `first_battle_in_ship` must only be set when the player's ship list loaded and shows no battles.
    """
    if hidden_profile:
        return {
            "predicted_rating": None,
            "tier_key": "hidden",
            "color": "#64748b",
            "confidence": "hidden",
            "breakdown": {"reason": "hidden_or_no_battles"},
        }
    if account_battles <= 0:
        return {
            "predicted_rating": None,
            "tier_key": "unrated",
            "color": "#64748b",
            "confidence": "none",
            "breakdown": {"reason": "no_pvp_battles"},
        }

    expected, expected_source = resolve_expected_values_detailed(
        ship_id,
        tier=tier,
        ship_type=ship_type,
        expected_map=expected_map,
        ships_meta=ships_meta,
    )
    used_fallback = expected_source != EXPECTED_SOURCE_EXACT

    # 1. Account baseline on the anchored 0-10 scale (single outcome representation: 70% PR, 30% WR)
    s_acct_pr = pr_to_rating(account_pr) if account_pr > 0 else wr_to_rating(account_wr)
    s_acct_wr = wr_to_rating(account_wr)
    s_acct = 0.70 * s_acct_pr + 0.30 * s_acct_wr

    # Maturity shrinkage for brand-new accounts (< 150 battles regress slightly toward 5.0)
    if account_battles < 150:
        mat = account_battles / 150.0
        s_acct = mat * s_acct + (1.0 - mat) * 5.0

    # 2. Same class+tier baseline when player has 0 battles in this exact ship
    s_context = s_acct
    ct_battles = int((class_tier_stats or {}).get("battles") or 0)
    if ct_battles >= 10:
        ct_pr = float((class_tier_stats or {}).get("pr") or 0.0)
        ct_wr = float((class_tier_stats or {}).get("win_rate") or account_wr)
        s_ct = 0.70 * (pr_to_rating(ct_pr) if ct_pr > 0 else wr_to_rating(ct_wr)) + 0.30 * wr_to_rating(ct_wr)
        w_ct = min(0.50, ct_battles / (ct_battles + 35.0))
        s_context = (1.0 - w_ct) * s_acct + w_ct * s_ct

    # 3. Ship-specific historic combat score (same absolute formula as actuals!)
    n_ship = int((ship_stats or {}).get("battles") or 0)
    s_ship = s_context
    ship_breakdown: dict[str, float] = {}
    w_ship = 0.0
    if n_ship > 0 and ship_stats is not None:
        raw_swr = ship_stats.get("win_rate")
        ship_wr = float(raw_swr) if raw_swr is not None else account_wr
        # Convert historic ship WR relative to 50% into a modest outcome adjustment (-0.45..+0.45)
        hist_win_adj = max(-0.45, min(0.45, (ship_wr - 50.0) * 0.04))
        has_util = any(ship_stats.get(k) is not None for k in ("avg_spotting", "avg_potential", "avg_planes"))
        s_ship_combat, ship_breakdown = score_combat_performance(
            ship_id=ship_id,
            tier=tier,
            ship_type=ship_type,
            avg_damage=float(ship_stats.get("avg_damage") or 0.0),
            avg_frags=float(ship_stats.get("avg_frags") or 0.0),
            avg_spotting=float(ship_stats.get("avg_spotting") or 0.0),
            avg_potential=float(ship_stats.get("avg_potential") or 0.0),
            avg_planes=float(ship_stats.get("avg_planes") or 0.0),
            expected=expected,
            population_baselines=population_baselines,
            win_adjustment=hist_win_adj,
            has_utility_data=has_util,
        )
        s_ship = s_ship_combat
        w_ship = min(0.70, n_ship / (n_ship + 25.0))

    blended = (1.0 - w_ship) * s_context + w_ship * s_ship

    # 4. Optional recent-form adjustment (+/- 0.5 max when tracked in local DB)
    recent_adj = 0.0
    if recent_pr_delta is not None and recent_battles > 0:
        w_rec = recent_battles / (recent_battles + 15.0)
        recent_adj = max(-0.5, min(0.5, (recent_pr_delta / 400.0) * w_rec))
        blended += recent_adj

    # 5. A player's first battle in a ship comes in below their usual level
    first_battle_adj = FIRST_BATTLE_IN_SHIP_ADJUSTMENT if first_battle_in_ship and n_ship == 0 else 0.0
    blended += first_battle_adj

    final = round(max(0.0, min(10.0, blended)), 2)
    tier_key, color = classify_rating(final)

    if used_fallback or ship_type in ("AirCarrier", "Submarine"):
        confidence = "low"
    elif n_ship >= 25 and account_battles >= 500:
        confidence = "high"
    elif account_battles >= 100:
        confidence = "medium"
    else:
        confidence = "low"

    return {
        "predicted_rating": final,
        "tier_key": tier_key,
        "color": color,
        "confidence": confidence,
        "breakdown": {
            "account_score": round(s_acct, 2),
            "context_score": round(s_context, 2),
            "ship_score": round(s_ship, 2),
            "ship_weight": round(w_ship, 2),
            "recent_adj": round(recent_adj, 2),
            "first_battle_adj": first_battle_adj,
            "expected_fallback": used_fallback,
            **ship_breakdown,
            "model_version": RATING_V2_MODEL_VERSION,
            "expected_source": expected_source,
            "expected_damage": round(expected.average_damage, 1),
            "expected_frags": round(expected.average_frags, 2),
            "expected_wr": round(expected.win_rate, 2),
        },
    }


def rate_actual_match(
    *,
    ship_id: int,
    tier: int,
    ship_type: str,
    battles_delta: int,
    wins_delta: int,
    damage_delta: int,
    frags_delta: int,
    spotting_delta: int,
    potential_delta: int,
    planes_delta: int,
    attribution_status: str,
    predicted_rating: float | None,
    expected_map: dict[int, ExpectedShipValues],
    ships_meta: dict[int, ShipMeta],
    population_baselines: dict[int, dict[str, float]] | None = None,
) -> dict[str, Any]:
    """Rate a player's actual post-game performance (0.0-10.0) on the same absolute scale.

    Only `exact` single-battle rows receive a `delta` / over-underperformer verdict.
    """
    if battles_delta <= 0 or attribution_status not in ("exact", "diluted"):
        return {
            "actual_rating": None,
            "tier_key": "hidden",
            "color": "#64748b",
            "delta": None,
            "performance_tag": None,
            "actual_pr": 0,
            "confidence": "hidden",
            "breakdown": {},
        }

    expected, used_fallback = resolve_expected_values(
        ship_id,
        tier=tier,
        ship_type=ship_type,
        expected_map=expected_map,
        ships_meta=ships_meta,
    )

    b = float(battles_delta)
    win_frac = max(0.0, min(1.0, wins_delta / b))
    # Single modest outcome factor (-0.35 loss .. +0.35 win) so a losing carry can still score 9.0+
    win_adj = (win_frac - 0.5) * 0.70

    score, breakdown = score_combat_performance(
        ship_id=ship_id,
        tier=tier,
        ship_type=ship_type,
        avg_damage=damage_delta / b,
        avg_frags=frags_delta / b,
        avg_spotting=spotting_delta / b,
        avg_potential=potential_delta / b,
        avg_planes=planes_delta / b,
        expected=expected,
        population_baselines=population_baselines,
        win_adjustment=win_adj,
    )
    pr_val = int(round(calculate_pr_single_ship(battles_delta, damage_delta, frags_delta, wins_delta, expected)))
    tier_key, color = classify_rating(score)

    # Gate delta & over/underperformer verdict strictly on `exact` single-battle attribution
    delta: float | None = None
    perf_tag: str | None = None
    if attribution_status == "exact" and predicted_rating is not None:
        delta = round(score - predicted_rating, 2)
        if delta >= 1.5:
            perf_tag = "overperformer"
        elif delta <= -1.5:
            perf_tag = "underperformer"
        else:
            perf_tag = "as_expected"

    confidence = "low" if (used_fallback or attribution_status != "exact" or ship_type in ("AirCarrier", "Submarine")) else "high"
    return {
        "actual_rating": score,
        "tier_key": tier_key,
        "color": color,
        "delta": delta,
        "performance_tag": perf_tag,
        "actual_pr": pr_val,
        "confidence": confidence,
        "breakdown": {**breakdown, "expected_fallback": used_fallback},
    }


# ---------------------------------------------------------------------------------------------
# Rating v2 ("Impact PR"): replay-verified XP-anchored composite, with an API-only fallback tier.
# ---------------------------------------------------------------------------------------------

V2_FACTOR_KEYS: tuple[str, ...] = ("X", "D", "K", "S", "O", "T", "A")
V2_FACTOR_NAMES: dict[str, str] = {
    "X": "xp",
    "D": "damage",
    "K": "frags",
    "S": "spotting",
    "O": "objectives",
    "T": "tanking",
    "A": "anti_air",
}
# Class weights for (X, D, K, S, O, T, A); each row sums to 1.0.
_V2_CLASS_WEIGHTS: dict[str, tuple[float, ...]] = {
    "Destroyer": (0.40, 0.18, 0.10, 0.12, 0.12, 0.04, 0.04),
    "Cruiser": (0.40, 0.24, 0.10, 0.08, 0.06, 0.07, 0.05),
    "Battleship": (0.40, 0.27, 0.10, 0.03, 0.03, 0.15, 0.02),
    "AirCarrier": (0.40, 0.26, 0.10, 0.14, 0.00, 0.02, 0.08),
    "Submarine": (0.40, 0.22, 0.12, 0.12, 0.10, 0.04, 0.00),
}
# Expected per-battle objective units ((capture/60) + (defense/40)) by class.
_V2_OBJECTIVE_BASELINES: dict[str, float] = {
    "Destroyer": 0.60,
    "Cruiser": 0.25,
    "Battleship": 0.10,
    "AirCarrier": 0.25,
    "Submarine": 0.30,
}
# Ranked against random averages of the same player in the same ship (350 players), by class:
# (damage, frags, spotting, potential damage, objective units). Smaller teams leave less to spot and sink,
# and more cap time per ship. Without this, a destroyer's normal ranked battle would score as a poor one.
# These are averages per battle, so they already hold the usual length of a ranked battle.
RANKED_EXPECTATION_RATIOS: dict[str, tuple[float, float, float, float, float]] = {
    "Destroyer": (0.93, 0.88, 0.62, 0.87, 1.02),
    "Cruiser": (0.96, 0.87, 0.70, 0.88, 1.13),
    "Battleship": (1.02, 0.92, 0.72, 0.91, 1.16),
    "AirCarrier": (0.94, 0.85, 0.73, 1.04, 0.82),
    "Submarine": (0.91, 0.92, 0.69, 0.86, 1.11),
}
# Class XP multiplier vs the lobby median (neutral until empirical baselines calibrate it).
_V2_XP_CLASS_K: dict[str, float] = {
    "Destroyer": 1.0,
    "Cruiser": 1.0,
    "Battleship": 1.0,
    "AirCarrier": 1.0,
    "Submarine": 1.0,
}
V2_FALLBACK_XP_WEIGHT = 0.55
# Tier B (no replay XP): share of the X weight moved straight onto damage, the closest API proxy for
# XP, before renormalizing. Spreading all of X proportionally over-weights noisy K/S/T/A factors.
V2_TIER_B_XP_TO_DAMAGE = 0.25
# Classes whose zero objective score in a single API battle is uninformative (capping isn't their job).
_V2_OBJECTIVE_REWARD_ONLY_CLASSES = frozenset({"Cruiser", "Battleship", "AirCarrier"})
V2_REFERENCE_DURATION_SEC = 840.0
V2_SHORT_GAME_SEC = 360
V2_MIN_LOBBY_MEDIAN_XP = 100.0
V2_MIN_LOBBY_VALID_XP_COUNT = 4
V2_EMPIRICAL_MIN_SAMPLES = 30
AFK_MAX_RAW_XP = 150
AFK_MAX_LIFE_SEC = 90


def is_afk_replay_row(player_row: dict[str, Any]) -> bool:
    """Heuristic AFK / instant-leaver detection on a normalized replay player row."""
    if player_row.get("is_afk") or player_row.get("is_leaver"):
        return True
    return (
        int(player_row.get("damage") or 0) == 0
        and int(player_row.get("raw_xp") or 0) < AFK_MAX_RAW_XP
        and int(player_row.get("life_time_sec") or 0) < AFK_MAX_LIFE_SEC
    )


def _percentile(sorted_vals: list[float], q: float) -> float:
    """Linear-interpolated percentile (q in 0..1) of an already sorted, non-empty list."""
    if len(sorted_vals) == 1:
        return float(sorted_vals[0])
    pos = q * (len(sorted_vals) - 1)
    lo = math.floor(pos)
    hi = min(lo + 1, len(sorted_vals) - 1)
    return float(sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (pos - lo))


def _competition_ranks(scores: dict[int, float]) -> dict[int, int]:
    """Tie-aware 1-based ranks (1, 2, 2, 4) by descending score."""
    ordered = sorted(scores.values(), reverse=True)
    first_pos: dict[float, int] = {}
    for i, v in enumerate(ordered):
        first_pos.setdefault(v, i + 1)
    return {acc: first_pos[v] for acc, v in scores.items()}


def _positive(v: Any) -> bool:
    try:
        return v is not None and float(v) > 0
    except (TypeError, ValueError):
        return False


def lobby_objective_zero(replay_players: list[dict[str, Any]]) -> bool | None:
    """True only when the replay proves nobody in the lobby earned capture or defence points.

    Any positive observation (AFK rows included) -> False. Domination `cp_*` fields are the only
    trustworthy zeroes (the legacy fields are synthesised as 0 when a build omits them), so if any
    row lacks them and nothing is positive the answer is unknown (None) and no override applies.
    """
    if not replay_players:
        return None
    known = True
    for row in replay_players:
        fields = ("cp_capture_points", "capture_points", "cp_dropped_points", "dropped_capture_points")
        if any(_positive(row.get(f)) for f in fields):
            return False
        if (
            row.get("cp_capture_points") is None
            or row.get("cp_dropped_points") is None
            or row.get("cp_objectives_null")
        ):
            known = False
    return True if known else None


def compute_match_xp_context(
    replay_players: list[dict[str, Any]],
    *,
    ships_meta: dict[int, ShipMeta] | None = None,
    duration_sec: int = 0,
) -> dict[str, Any]:
    """Lobby-relative XP context for one replay roster (AFK rows excluded from the baselines)."""
    valid: list[float] = []
    by_team: dict[str, list[float]] = {}
    for row in replay_players:
        raw = row.get("raw_xp")
        if raw is None or int(raw) <= 0 or is_afk_replay_row(row):
            continue
        valid.append(float(raw))
        by_team.setdefault(str(row.get("team_id")), []).append(float(raw))
    valid.sort()

    def _score(row: dict[str, Any]) -> float | None:
        v = row.get("xp")
        if v is None:
            v = row.get("raw_xp")
        return None if v is None else float(v)

    match_scores: dict[int, float] = {}
    team_scores: dict[str, dict[int, float]] = {}
    for row in replay_players:
        sc = _score(row)
        if sc is None or row.get("account_db_id") is None:
            continue
        acc = int(row["account_db_id"])
        match_scores[acc] = sc
        team_scores.setdefault(str(row.get("team_id")), {})[acc] = sc
    team_rank: dict[int, int] = {}
    for scores in team_scores.values():
        team_rank.update(_competition_ranks(scores))

    tiers = [
        ships_meta[int(row["ship_id"])].tier
        for row in replay_players
        if ships_meta and row.get("ship_id") is not None and int(row["ship_id"]) in ships_meta
    ]
    tiers = [t for t in tiers if t and t > 0]
    return {
        "lobby_median_raw_xp": _percentile(valid, 0.5) if valid else None,
        "lobby_p25_raw_xp": _percentile(valid, 0.25) if valid else None,
        "lobby_p75_raw_xp": _percentile(valid, 0.75) if valid else None,
        "valid_xp_count": len(valid),
        "team_medians_raw_xp": {t: float(median(v)) for t, v in by_team.items()},
        "match_rank_by_account": _competition_ranks(match_scores),
        "team_rank_by_account": team_rank,
        "min_tier": min(tiers) if tiers else None,
        "max_tier": max(tiers) if tiers else None,
        "match_top_tier": max(tiers) if tiers else None,
        "short_game": 0 < duration_sec < V2_SHORT_GAME_SEC,
        "lobby_objective_zero": lobby_objective_zero(replay_players),
    }


def _clamp(x: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, x))


def v2_class_weights(ship_type: str) -> dict[str, float]:
    """Base (X, D, K, S, O, T, A) weights for a class (cruiser weights for unknown classes)."""
    return dict(zip(V2_FACTOR_KEYS, _V2_CLASS_WEIGHTS.get(ship_type, _V2_CLASS_WEIGHTS["Cruiser"]), strict=True))


def v2_effective_weights(
    base: dict[str, float],
    *,
    tier_a: bool,
    used_fallback: bool,
    match_has_carriers: bool | None,
    has_objectives: bool,
) -> dict[str, float]:
    """Final per-factor weights for one rating, exactly as `rate_actual_match_v2` applies them.

    Shared with the admin what-if simulator so default weights reproduce stored scores.
    """
    weights = {k: float(base.get(k, 0.0)) for k in V2_FACTOR_KEYS}
    if match_has_carriers is False:
        weights["A"] = 0.0
    if tier_a:
        if used_fallback:
            # Unknown ship expectations: lean on lobby-relative XP, which needs none.
            rest = sum(weights[k] for k in V2_FACTOR_KEYS if k != "X")
            scale = (1.0 - V2_FALLBACK_XP_WEIGHT) / rest if rest > 0 else 0.0
            weights = {k: (V2_FALLBACK_XP_WEIGHT if k == "X" else weights[k] * scale) for k in V2_FACTOR_KEYS}
        wsum = sum(weights.values())
        if wsum > 0 and abs(wsum - 1.0) > 1e-9:  # e.g. anti-air dropped in a carrier-less match
            weights = {k: v / wsum for k, v in weights.items()}
        return weights
    weights["D"] += weights["X"] * (V2_TIER_B_XP_TO_DAMAGE / 0.40) if weights["X"] > 0 else 0.0
    active = [k for k in V2_FACTOR_KEYS if k != "X" and (k != "O" or has_objectives) and weights[k] > 0]
    total = sum(weights[k] for k in active)
    return {k: (weights[k] / total if (k in active and total > 0) else 0.0) for k in V2_FACTOR_KEYS}


def v2_composite_to_score(composite: float) -> float:
    """Map a v2 composite ratio onto the 0-10 rating scale (clamped, 2 dp)."""
    return round(max(0.0, min(10.0, _piecewise_linear(max(0.0, composite), _COMBAT_RATIO_ANCHORS))), 2)


def impact_pr_to_rating_v2(impact_pr: float) -> float:
    """Invert `impact_pr_from_composite` and map onto the Rating v2 0-10 scale.

    Used only as an estimate when an Impact PR is present without a stored Rating v2 score.
    """
    composite = max(0.0, 1.0 + (float(impact_pr) - 1150.0) / 1500.0)
    return v2_composite_to_score(composite)


def resolve_ship_expected_raw_xp(
    ship_id: int,
    *,
    empirical_xp_baselines: dict[str, Any] | None = None,
    population_baselines: dict[int, dict[str, float]] | None = None,
) -> tuple[float | None, str | None]:
    """Resolve a strictly single-ship expected de-won Raw XP baseline.

    Sources (never falls back to class / ship-type averages):
    1. Replay-verified per-ship empirical median (`ship_empirical`, >= 30 samples)
    2. WG Vortex per-ship aggregated `original_exp` (`ship_vortex`, >= 2 players or >= 30 battles)
    When both exist, blends smoothly toward the replay empirical baseline as samples grow.
    """
    emp = empirical_xp_baselines or {}
    emp_is_ship = emp.get("cohort_is_ship", True) is not False
    n_emp = int(emp.get("cohort_samples") or 0) if emp_is_ship else 0
    emp_xp = float(emp.get("ship_expected_raw_xp") or 0.0) if emp_is_ship else 0.0
    has_emp = n_emp >= V2_EMPIRICAL_MIN_SAMPLES and math.isfinite(emp_xp) and emp_xp > 0

    pop = (population_baselines or {}).get(ship_id) or {}
    pop_xp = float(pop.get("avg_raw_xp") or 0.0)
    pop_players = float(pop.get("xp_sample_players") or 0.0)
    pop_battles = float(pop.get("xp_total_battles") or 0.0)
    has_pop = (
        math.isfinite(pop_xp)
        and 100.0 <= pop_xp <= 4000.0
        and (pop_players >= 2.0 or pop_battles >= 30.0)
    )

    if has_emp and has_pop:
        w = min(0.85, n_emp / (n_emp + 60.0))
        return w * emp_xp + (1.0 - w) * pop_xp, "ship_empirical"
    if has_emp:
        return emp_xp, "ship_empirical"
    if has_pop:
        return pop_xp, "ship_vortex"
    return None, None


def rate_actual_match_v2(
    *,
    ship_id: int,
    tier: int,
    ship_type: str,
    battles_delta: int,
    wins_delta: int,
    damage_delta: int,
    frags_delta: int,
    spotting_delta: int,
    potential_delta: int,
    planes_delta: int,
    attribution_status: str,
    predicted_rating: float | None,
    expected_map: dict[int, ExpectedShipValues],
    ships_meta: dict[int, ShipMeta],
    population_baselines: dict[int, dict[str, float]] | None = None,
    post_source: str = "wg_api",
    raw_xp: int | None = None,
    base_xp: int | None = None,
    capture_points: float | None = None,
    dropped_capture_points: float | None = None,
    life_time_sec: int | None = None,
    duration_sec: int | None = None,
    survived: bool | None = None,
    team_damage: int = 0,
    match_xp_context: dict[str, Any] | None = None,
    empirical_xp_baselines: dict[str, Any] | None = None,
    is_afk: bool = False,
    base_xp_team_rank: int | None = None,
    base_xp_match_rank: int | None = None,
    team_median_raw_xp: float | None = None,
    match_has_carriers: bool | None = None,
    ranked: bool = False,
) -> dict[str, Any]:
    """Rating v2 actual performance: 0-10 score plus an Impact PR on the PR scale.

    `match_has_carriers`: False drops the anti-air factor (no planes to shoot), True scores it
    normally, None (roster unknown, e.g. API-only battle records) makes it reward-only so a
    zero is never counted against the player.
    `ranked`: measure against what the same ships do in ranked battles. Classic PR keeps its usual formula.

    Tier A (`replay_verified`): exact replay row with raw (pre-multiplier) XP and a usable lobby
    median; XP relative to the lobby anchors 40% of the composite. Tier B (`api_exact` /
    `api_diluted`): XP unavailable, so the remaining factors are renormalized. Callers pass the
    Domination `cp_*` objective points in `capture_points` / `dropped_capture_points` when present.
    """
    if battles_delta <= 0 or attribution_status not in ("exact", "diluted"):
        return {
            "actual_rating": None,
            "tier_key": "hidden",
            "color": "#64748b",
            "delta": None,
            "performance_tag": None,
            "actual_pr": 0,
            "actual_classic_pr": 0,
            "actual_impact_pr": None,
            "signal_tier": None,
            "confidence": "hidden",
            "expected_source": None,
            "breakdown": {},
        }

    expected, expected_source = resolve_expected_values_detailed(
        ship_id, tier=tier, ship_type=ship_type, expected_map=expected_map, ships_meta=ships_meta
    )
    used_fallback = expected_source != EXPECTED_SOURCE_EXACT
    util = _utility_baselines(
        ship_id, tier=tier, ship_type=ship_type, population_baselines=population_baselines
    )
    classic_expected = expected
    ranked_objectives = 1.0
    if ranked and ship_type in RANKED_EXPECTATION_RATIOS:
        r_damage, r_frags, r_spotting, r_potential, ranked_objectives = RANKED_EXPECTATION_RATIOS[ship_type]
        expected = replace(
            expected,
            average_damage=expected.average_damage * r_damage,
            average_frags=expected.average_frags * r_frags,
        )
        util = {**util, "spotting": util["spotting"] * r_spotting, "potential": util["potential"] * r_potential}
    ctx = match_xp_context or {}
    lobby_median = ctx.get("lobby_median_raw_xp")
    valid_xp_count = ctx.get("valid_xp_count")
    xp_verified = ctx.get("xp_verified")
    dur = int(duration_sec or 0)
    short_game = bool(ctx.get("short_game")) or (0 < dur < V2_SHORT_GAME_SEC)

    tier_a = (
        post_source == "replay"
        and attribution_status == "exact"
        and raw_xp is not None
        and raw_xp > 0
        and lobby_median is not None
        and float(lobby_median) >= V2_MIN_LOBBY_MEDIAN_XP
        and (valid_xp_count is None or int(valid_xp_count) >= V2_MIN_LOBBY_VALID_XP_COUNT)
        and (xp_verified is not False)
    )

    # Per-battle values (exact rows have b == 1; diluted API rows average over the delta).
    b = float(battles_delta)
    dmg = damage_delta / b
    frags = frags_delta / b
    spot = spotting_delta / b
    pot = potential_delta / b
    planes = planes_delta / b
    win_frac = _clamp(wins_delta / b, 0.0, 1.0)
    has_objectives = capture_points is not None or dropped_capture_points is not None

    tf = _clamp(dur / V2_REFERENCE_DURATION_SEC, 0.5, 1.0) if (tier_a and dur > 0 and not ranked) else 1.0
    weights = dict(zip(V2_FACTOR_KEYS, _V2_CLASS_WEIGHTS.get(ship_type, _V2_CLASS_WEIGHTS["Cruiser"]), strict=True))

    ratios: dict[str, float] = {}
    xp_detail: dict[str, Any] = {}
    if tier_a:
        raw_xp_v = float(raw_xp or 0)
        emp = empirical_xp_baselines or {}
        k_class = float(emp.get("k_class") or _V2_XP_CLASS_K.get(ship_type, 1.0))
        x_lobby = raw_xp_v / (float(lobby_median or 0) * k_class)
        n_emp = int(emp.get("cohort_samples") or 0)
        ship_exp_xp = float(emp.get("ship_expected_raw_xp") or 0.0)
        alpha = 0.0
        if n_emp >= V2_EMPIRICAL_MIN_SAMPLES and ship_exp_xp > 0:
            alpha = min(0.50, n_emp / (n_emp + 60.0))
            ratios["X"] = min(2.5, (1 - alpha) * x_lobby + alpha * (raw_xp_v / ship_exp_xp))
        else:
            ratios["X"] = min(2.5, x_lobby)
        xp_detail = {"x_lobby": round(x_lobby, 3), "xp_alpha": round(alpha, 3), "k_class": k_class}

    ratios["D"] = _clamp(dmg / max(1.0, expected.average_damage * tf), 0.0, 3.0)
    ratios["K"] = min(2.6, math.log1p(max(0.0, frags / max(0.15, expected.average_frags))) / math.log(2.0))
    ratios["S"] = _clamp(spot / max(1.0, util["spotting"] * tf), 0.0, 2.5) if weights["S"] > 0 else 1.0
    obj_units = (capture_points or 0.0) / 60.0 + (dropped_capture_points or 0.0) / 40.0
    obj_c = _V2_OBJECTIVE_BASELINES.get(ship_type, 0.45) * ranked_objectives
    ratios["O"] = _clamp(obj_units / obj_c, 0.0, 3.0) if weights["O"] > 0 else 1.0
    if life_time_sec is not None and dur > 0:
        life_share = _clamp(life_time_sec / dur, 0.0, 1.0)
    else:
        life_share = 1.0 if survived else 0.5
    ratios["T"] = _clamp(
        0.6 * (pot / max(1.0, util["potential"] * tf)) + 0.4 * (life_share / 0.65), 0.0, 2.5
    )
    ratios["A"] = _clamp(planes / max(0.5, util["planes"]), 0.0, 2.5) if weights["A"] > 0 else 1.0
    if match_has_carriers is None:
        ratios["A"] = max(1.0, ratios["A"])
    if not tier_a and ship_type in _V2_OBJECTIVE_REWARD_ONLY_CLASSES:
        ratios["O"] = max(1.0, ratios["O"])
    # Nobody in the lobby earned objective points (no-cap mode, early end...): the expectation is
    # zero, so zero is normal rather than a 0x failure.
    objective_neutral = ctx.get("lobby_objective_zero") is True and obj_units <= 0
    if objective_neutral:
        ratios["O"] = 1.0

    weights = v2_effective_weights(
        weights,
        tier_a=tier_a,
        used_fallback=used_fallback,
        match_has_carriers=match_has_carriers,
        has_objectives=has_objectives,
    )

    win_adj_c = (win_frac - 0.5) * 0.10  # +/-0.05 for a single win / loss
    team_dmg_pen = 0.002 * (max(0.0, team_damage / b) / 1000.0)
    weighted = sum(weights[k] * ratios.get(k, 0.0) for k in V2_FACTOR_KEYS if weights[k] > 0)
    composite = max(0.0, weighted + win_adj_c - team_dmg_pen)
    impact_pr = impact_pr_from_composite(composite)
    score = v2_composite_to_score(composite)
    classic_pr = int(
        round(calculate_pr_single_ship(battles_delta, damage_delta, frags_delta, wins_delta, classic_expected))
    )
    tier_key, color = classify_rating(score)

    if tier_a:
        signal_tier = "replay_verified"
        confidence = "medium" if (short_game or used_fallback) else "high"
    else:
        signal_tier = "api_exact" if attribution_status == "exact" else "api_diluted"
        confidence = (
            "medium"
            if attribution_status == "exact" and not used_fallback and ship_type not in ("AirCarrier", "Submarine")
            else "low"
        )
    if is_afk:
        confidence = "low"

    delta: float | None = None
    perf_tag: str | None = None
    if attribution_status == "exact" and predicted_rating is not None and not is_afk:
        delta = round(score - predicted_rating, 2)
        if delta >= 1.5:
            perf_tag = "overperformer"
        elif delta <= -1.5:
            perf_tag = "underperformer"
        else:
            perf_tag = "as_expected"

    factors = [
        {
            "key": k,
            "name": V2_FACTOR_NAMES[k],
            "ratio": round(ratios[k], 3),
            "weight": round(weights[k], 4),
            "contribution": round(weights[k] * ratios[k], 4),
            **({"neutral_reason": "no_lobby_objectives"} if k == "O" and objective_neutral else {}),
        }
        for k in V2_FACTOR_KEYS
        if k in ratios and weights[k] > 0
    ]
    expected_raw_xp, expected_raw_xp_source = resolve_ship_expected_raw_xp(
        ship_id,
        empirical_xp_baselines=empirical_xp_baselines,
        population_baselines=population_baselines,
    )
    expected_raw_xp_fields: dict[str, Any] = (
        {
            "expected_raw_xp": round(expected_raw_xp, 1),
            "expected_raw_xp_source": expected_raw_xp_source,
        }
        if expected_raw_xp is not None
        else {}
    )
    return {
        "actual_rating": score,
        "tier_key": tier_key,
        "color": color,
        "delta": delta,
        "performance_tag": perf_tag,
        "actual_pr": classic_pr,
        "actual_classic_pr": classic_pr,
        "actual_impact_pr": impact_pr,
        "signal_tier": signal_tier,
        "confidence": confidence,
        "expected_source": expected_source,
        "breakdown": {
            "model_version": RATING_V2_MODEL_VERSION,
            "signal_tier": signal_tier,
            "expected_source": expected_source,
            "expected_damage": round(expected.average_damage, 1),
            "expected_frags": round(expected.average_frags, 2),
            # Ship utility baselines (unscaled; multiply by time_factor like the S / T ratios do).
            "expected_spotting": round(util["spotting"], 1),
            "expected_potential": round(util["potential"], 1),
            **expected_raw_xp_fields,
            "classic_pr": classic_pr,
            "impact_pr": impact_pr,
            "composite_ratio": round(composite, 3),
            "win_adjustment": round(win_adj_c, 3),
            "team_damage_penalty": round(team_dmg_pen, 4),
            "time_factor": round(tf, 3),
            "raw_xp": raw_xp,
            "base_xp": base_xp,
            "base_xp_team_rank": base_xp_team_rank,
            "base_xp_match_rank": base_xp_match_rank,
            "lobby_median_raw_xp": lobby_median,
            "team_median_raw_xp": team_median_raw_xp,
            "short_game": short_game,
            "is_afk": is_afk,
            "expected_fallback": used_fallback,
            **xp_detail,
            "factors": factors,
        },
    }


CAREER_API_WEIGHT = 0.6
CAREER_PRIOR_BATTLES = 30.0
CAREER_MIN_REPLAY_BATTLES = 30


def compute_career_impact_pr(
    *,
    replay_impact_prs: list[tuple[float, float]],
    api_impact_prs: list[float],
    ship_norm_pr: float,
) -> dict[str, Any]:
    """Blend per-battle Impact PRs into a career value, shrunk toward ship-normalized PR.

    Replay-verified battles carry their own weight (e.g. 0.5 for short games); API-only battles
    count 0.6 each; the ship-normalized career PR acts as a 30-battle prior.
    """
    sum_w_a = sum(max(0.0, w) for _, w in replay_impact_prs)
    sum_a = sum(ipr * max(0.0, w) for ipr, w in replay_impact_prs)
    sum_b = sum(api_impact_prs)
    num = sum_a + CAREER_API_WEIGHT * sum_b + CAREER_PRIOR_BATTLES * ship_norm_pr
    den = sum_w_a + CAREER_API_WEIGHT * len(api_impact_prs) + CAREER_PRIOR_BATTLES
    return {
        "impact_pr": int(round(num / den)),
        "replay_battles": len(replay_impact_prs),
        "api_battles": len(api_impact_prs),
        "provisional": len(replay_impact_prs) < CAREER_MIN_REPLAY_BATTLES,
    }


def compute_career_impact_rating(
    *,
    replay_ratings: list[tuple[float, float]],
    api_ratings: list[float],
    prior_rating: float,
) -> float:
    """Blend per-battle Rating v2 scores with the same replay/API/prior weights as `compute_career_impact_pr`."""
    sum_w_a = sum(max(0.0, w) for _, w in replay_ratings)
    sum_a = sum(r * max(0.0, w) for r, w in replay_ratings)
    sum_b = sum(api_ratings)
    num = sum_a + CAREER_API_WEIGHT * sum_b + CAREER_PRIOR_BATTLES * prior_rating
    den = sum_w_a + CAREER_API_WEIGHT * len(api_ratings) + CAREER_PRIOR_BATTLES
    return round(max(0.0, min(10.0, num / den)), 2)


def summarize_teams_and_briefing(
    players: list[dict[str, Any]],
    *,
    lang: str = "zh",
) -> dict[str, Any]:
    """Compute Friendly vs Enemy team averages (keeping hidden profiles out of observed means)
    and generate concise chat-ready tactical briefing text (上等马/下等马/隐藏马).
    """

    def _team_agg(team: str) -> dict[str, Any]:
        roster = [p for p in players if p.get("team") == team]
        observed = [p for p in roster if not p.get("hidden_profile") and p.get("predicted_rating") is not None]
        hidden_cnt = sum(1 for p in roster if p.get("hidden_profile"))
        unobserved_cnt = len(roster) - len(observed)

        obs_wr = [float(p["account_wr"]) for p in observed if p.get("account_wr") is not None]
        obs_wwr = [float(p["weighted_wr"]) for p in observed if p.get("weighted_wr") is not None]
        obs_battles = [int(p["account_battles"]) for p in observed if p.get("account_battles") is not None]
        obs_pred = [float(p["predicted_rating"]) for p in observed]

        # Imputed mean fills in hidden and unavailable players with their priors (explicitly disclosed!)
        imputed_pred = [
            *obs_pred,
            *([HIDDEN_PROFILE_RATING_PRIOR] * hidden_cnt),
            *([UNKNOWN_RATING_PRIOR] * (unobserved_cnt - hidden_cnt)),
        ]

        actual_exact = [
            float(p["actual_rating"])
            for p in roster
            if p.get("post_status") == "exact" and p.get("actual_rating") is not None
        ]

        return {
            "total_players": len(roster),
            "observed_count": len(observed),
            "hidden_count": hidden_cnt,
            "avg_account_wr": round(sum(obs_wr) / len(obs_wr), 2) if obs_wr else 0.0,
            "avg_weighted_wr": round(sum(obs_wwr) / len(obs_wwr), 2) if obs_wwr else 0.0,
            "avg_battles": round(sum(obs_battles) / len(obs_battles), 1) if obs_battles else 0.0,
            "avg_predicted_rating": round(sum(obs_pred) / len(obs_pred), 2) if obs_pred else None,
            "imputed_predicted_rating": round(sum(imputed_pred) / len(imputed_pred), 2) if imputed_pred else None,
            "avg_actual_rating": round(sum(actual_exact) / len(actual_exact), 2) if actual_exact else None,
            "actual_exact_count": len(actual_exact),
        }

    friendly = _team_agg("friendly")
    enemy = _team_agg("enemy")

    # Edge indicator based on imputed predicted difference (no uncalibrated fake win-%)
    f_est = friendly["imputed_predicted_rating"] or 5.0
    e_est = enemy["imputed_predicted_rating"] or 5.0
    diff = round(f_est - e_est, 2)
    if diff >= 0.65:
        edge = "strong_friendly"
    elif diff >= 0.25:
        edge = "slight_friendly"
    elif diff <= -0.65:
        edge = "strong_enemy"
    elif diff <= -0.25:
        edge = "slight_enemy"
    else:
        edge = "even"

    def _callout_ships(team: str) -> tuple[list[str], list[str], list[str]]:
        strong: list[str] = []
        weak: list[str] = []
        hidden: list[str] = []
        for p in players:
            if p.get("team") != team:
                continue
            ship_label = str(p.get("ship_name_zh" if lang == "zh" else "ship_name_en") or p.get("ship_name") or "未知舰艇")
            if p.get("hidden_profile"):
                hidden.append(ship_label)
            elif p.get("predicted_rating") is not None:
                r = float(p["predicted_rating"])
                if r >= 7.0:
                    strong.append(ship_label)
                elif r <= 3.5:
                    weak.append(ship_label)
        return strong, weak, hidden

    f_strong, f_weak, f_hid = _callout_ships("friendly")
    e_strong, e_weak, e_hid = _callout_ships("enemy")

    if lang == "zh":
        def _fmt_zh(items: list[str]) -> str:
            return " ".join(items) if items else "无"
        briefing_zh = (
            f"我方上等马：{_fmt_zh(f_strong)}。"
            f"我方下等马：{_fmt_zh(f_weak)}。"
            f"我方隐藏马：{_fmt_zh(f_hid)}。"
            f"敌方上等马：{_fmt_zh(e_strong)}。"
            f"敌方下等马：{_fmt_zh(e_weak)}。"
            f"敌方隐藏马：{_fmt_zh(e_hid)}。"
        )
        briefing_en = (
            f"Allies Strong: {', '.join(f_strong) or 'None'} | Weak: {', '.join(f_weak) or 'None'} | Hidden: {', '.join(f_hid) or 'None'}. "
            f"Enemies Strong: {', '.join(e_strong) or 'None'} | Weak: {', '.join(e_weak) or 'None'} | Hidden: {', '.join(e_hid) or 'None'}."
        )
    else:
        briefing_en = (
            f"Allies Strong: {', '.join(f_strong) or 'None'} | Weak: {', '.join(f_weak) or 'None'} | Hidden: {', '.join(f_hid) or 'None'}. "
            f"Enemies Strong: {', '.join(e_strong) or 'None'} | Weak: {', '.join(e_weak) or 'None'} | Hidden: {', '.join(e_hid) or 'None'}."
        )
        briefing_zh = briefing_en

    return {
        "friendly": friendly,
        "enemy": enemy,
        "rating_diff": diff,
        "edge": edge,
        "briefing_zh": briefing_zh,
        "briefing_en": briefing_en,
    }
