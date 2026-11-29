"""Calibrated 0.0-10.0 Predicted & Actual Performance Rating Engine (model v1).

Both Predicted (pre-match historic) and Actual (post-game single-battle) ratings share
one unified absolute 0-10 scale anchored to existing PR/WR color tiers in `pr.py`:
- Raw WG `xp` is intentionally excluded from scoring because WG includes Premium (+65%).
- Missing expected values fall back to tier+class medians (confidence='low'), never 0.
- Hidden profiles stay out of observed distributions and are disclosed explicitly.
- Single-battle delta badges enforce a +/- 1.5 dead zone and are gated on `exact` rows.
"""

from __future__ import annotations

import math
from statistics import median
from typing import Any

from wows_bot.db.repository import ShipMeta
from wows_bot.services.pr import ExpectedShipValues, calculate_pr_single_ship

RATING_MODEL_VERSION = "v1"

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
    exact = expected_map.get(ship_id)
    if exact is not None and exact.average_damage > 0 and exact.average_frags > 0:
        return exact, False

    # Fallback 1: median across ships of the same (tier, ship_type)
    same_ct: list[ExpectedShipValues] = []
    same_t: list[ExpectedShipValues] = []
    for sid, ev in expected_map.items():
        if ev.average_damage <= 0 or ev.average_frags <= 0:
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
            True,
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
        True,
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
) -> dict[str, Any]:
    """Predict a player's 0.0-10.0 performance in this ship based on historic data."""
    if hidden_profile or account_battles <= 0:
        return {
            "predicted_rating": None,
            "tier_key": "hidden",
            "color": "#64748b",
            "confidence": "hidden",
            "breakdown": {"reason": "hidden_or_no_battles"},
        }

    expected, used_fallback = resolve_expected_values(
        ship_id,
        tier=tier,
        ship_type=ship_type,
        expected_map=expected_map,
        ships_meta=ships_meta,
    )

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
            "expected_fallback": used_fallback,
            **ship_breakdown,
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
        hidden_cnt = len(roster) - len(observed)

        obs_wr = [float(p["account_wr"]) for p in observed if p.get("account_wr") is not None]
        obs_wwr = [float(p["weighted_wr"]) for p in observed if p.get("weighted_wr") is not None]
        obs_battles = [int(p["account_battles"]) for p in observed if p.get("account_battles") is not None]
        obs_pred = [float(p["predicted_rating"]) for p in observed]

        # Imputed mean includes hidden players at 5.0 prior (explicitly disclosed!)
        imputed_pred = [*obs_pred, *([5.0] * hidden_cnt)]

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
            if p.get("hidden_profile") or p.get("predicted_rating") is None:
                hidden.append(ship_label)
            else:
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
