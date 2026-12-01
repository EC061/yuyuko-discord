"""Official WoWS Numbers Personal Rating (PR) calculation and color helpers."""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ExpectedShipValues:
    ship_id: int
    average_damage: float
    average_frags: float
    win_rate: float


@dataclass(frozen=True, slots=True)
class ShipNormalizedPRResult:
    """Career PR where every battle counts equally, regardless of the ship's expected damage."""

    ship_norm_pr: float
    classic_pr: float
    total_ships: int
    exact_ships: int
    fallback_ships: int
    unrated_ships: int
    covered_battles: int
    total_battles: int


# Battles at which a ship's own ratios get half weight vs its class mean (small-sample shrinkage).
SHIP_NORM_SHRINK_BATTLES = 20.0
IMPACT_PR_MAX = 3500


@dataclass(frozen=True, slots=True)
class PRRating:
    value: int
    tier_key: str
    color: str
    next_value: int


PR_THRESHOLDS: tuple[tuple[int, str, str], ...] = (
    (2450, "super_unicum", "#8b0dc5"),
    (2100, "unicum", "#b832e6"),
    (1750, "great", "#00a699"),
    (1550, "very_good", "#2b7a0b"),
    (1350, "good", "#42a800"),
    (1100, "average", "#d48b00"),
    (750, "below_avg", "#ea580c"),
    (1, "bad", "#dc2626"),
    (0, "unrated", "#64748b"),
)


def classify_pr(pr_value: float) -> PRRating:
    val = max(0, int(round(pr_value)))
    if val <= 0:
        return PRRating(value=0, tier_key="unrated", color="#8c96a6", next_value=750)
    for idx, (threshold, key, color) in enumerate(PR_THRESHOLDS):
        if val >= threshold:
            next_val = PR_THRESHOLDS[idx - 1][0] - val if idx > 0 else 0
            return PRRating(value=val, tier_key=key, color=color, next_value=max(0, next_val))
    return PRRating(value=val, tier_key="bad", color="#fe0e00", next_value=max(0, 750 - val))


def win_rate_color(win_rate_pct: float) -> str:
    if win_rate_pct >= 65:
        return "#8b0dc5"
    if win_rate_pct >= 60:
        return "#b832e6"
    if win_rate_pct >= 56:
        return "#00a699"
    if win_rate_pct >= 54:
        return "#2b7a0b"
    if win_rate_pct >= 52:
        return "#42a800"
    if win_rate_pct >= 49:
        return "#d48b00"
    if win_rate_pct >= 47:
        return "#ea580c"
    return "#dc2626"


def calculate_pr_single_ship(
    battles: int,
    damage: float,
    frags: float,
    wins: float,
    expected: ExpectedShipValues | None,
) -> float:
    """Calculate PR for one ship (works for single game or cumulative totals)."""
    if battles <= 0 or expected is None:
        return 0.0
    exp_dmg = expected.average_damage * battles
    exp_frags = expected.average_frags * battles
    exp_wins = (expected.win_rate / 100.0) * battles
    return _pr_from_totals(damage, frags, wins, exp_dmg, exp_frags, exp_wins)


def calculate_pr_aggregate(
    ship_rows: Iterable[tuple[int, int, float, float, float]],
    expected_map: dict[int, ExpectedShipValues],
) -> float:
    """Calculate aggregate PR across multiple ships.

    Each item in ``ship_rows`` is ``(ship_id, battles, total_damage, total_frags, total_wins)``.
    """
    act_dmg = 0.0
    act_frags = 0.0
    act_wins = 0.0
    exp_dmg = 0.0
    exp_frags = 0.0
    exp_wins = 0.0

    for ship_id, battles, dmg, frags, wins in ship_rows:
        if battles <= 0:
            continue
        exp = expected_map.get(ship_id)
        if exp is None or exp.average_damage <= 0:
            continue
        act_dmg += dmg
        act_frags += frags
        act_wins += wins
        exp_dmg += exp.average_damage * battles
        exp_frags += exp.average_frags * battles
        exp_wins += (exp.win_rate / 100.0) * battles

    return _pr_from_totals(act_dmg, act_frags, act_wins, exp_dmg, exp_frags, exp_wins)


def _pr_from_totals(
    act_dmg: float,
    act_frags: float,
    act_wins: float,
    exp_dmg: float,
    exp_frags: float,
    exp_wins: float,
) -> float:
    if (
        not (math.isfinite(exp_dmg) and math.isfinite(exp_frags) and math.isfinite(exp_wins))
        or exp_dmg < 1.0
        or exp_frags < 0.01
        or exp_wins <= 0.0
    ):
        return 0.0

    r_dmg = act_dmg / exp_dmg
    r_frags = act_frags / exp_frags
    r_wins = act_wins / exp_wins
    if not (math.isfinite(r_dmg) and math.isfinite(r_frags) and math.isfinite(r_wins)):
        return 0.0

    n_dmg = max(0.0, (r_dmg - 0.4) / (1.0 - 0.4))
    n_frags = max(0.0, (r_frags - 0.1) / (1.0 - 0.1))
    n_wins = max(0.0, (r_wins - 0.7) / (1.0 - 0.7))

    val = 700.0 * n_dmg + 300.0 * n_frags + 150.0 * n_wins
    return val if math.isfinite(val) else 0.0


def _valid_expected(exp: ExpectedShipValues | None) -> bool:
    return (
        exp is not None
        and math.isfinite(exp.average_damage)
        and math.isfinite(exp.average_frags)
        and math.isfinite(exp.win_rate)
        and exp.average_damage >= 1.0
        and exp.average_frags >= 0.01
        and 0.0 < exp.win_rate <= 100.0
    )


def _normalize_pr_ratios(r_dmg: float, r_frags: float, r_wins: float) -> float:
    n_dmg = max(0.0, (r_dmg - 0.4) / (1.0 - 0.4))
    n_frags = max(0.0, (r_frags - 0.1) / (1.0 - 0.1))
    n_wins = max(0.0, (r_wins - 0.7) / (1.0 - 0.7))
    return 700.0 * n_dmg + 300.0 * n_frags + 150.0 * n_wins


def calculate_pr_ship_normalized(
    ship_rows: Iterable[tuple[int, int, float, float, float]],
    expected_map: dict[int, ExpectedShipValues],
    *,
    ship_classes: dict[int, str] | None = None,
    fallback_resolver: Callable[[int], ExpectedShipValues | None] | None = None,
) -> ShipNormalizedPRResult:
    """Battle-weighted mean of per-ship PR ratios, shrunk toward the class mean for small samples.

    Classic aggregate PR divides summed damage by summed expected damage, so high-expected ships
    (battleships) dominate a mixed career. Here each ship contributes its own ratios weighted by
    battles only. ``ship_rows`` items are ``(ship_id, battles, total_damage, total_frags, total_wins)``.
    """
    rows = [r for r in ship_rows if r[1] > 0]
    classic = calculate_pr_aggregate(rows, expected_map)

    covered: list[tuple[str, float, float, float, float]] = []  # (class, b, r_dmg, r_frags, r_wins)
    exact = fallback = unrated = 0
    total_battles = 0
    for ship_id, battles, dmg, frags, wins in rows:
        total_battles += battles
        exp = expected_map.get(ship_id)
        if exp is not None and _valid_expected(exp):
            exact += 1
        else:
            exp = fallback_resolver(ship_id) if fallback_resolver is not None else None
            if exp is None or not _valid_expected(exp):
                unrated += 1
                continue
            fallback += 1
        b = float(battles)
        covered.append(
            (
                ship_classes.get(ship_id, "_all") if ship_classes else "_all",
                b,
                dmg / (exp.average_damage * b),
                frags / (exp.average_frags * b),
                wins / ((exp.win_rate / 100.0) * b),
            )
        )

    covered_battles = int(sum(c[1] for c in covered))
    ship_norm = 0.0
    if covered:
        sums: dict[str, list[float]] = {}
        for cls, b, rd, rf, rw in covered:
            acc = sums.setdefault(cls, [0.0, 0.0, 0.0, 0.0])
            acc[0] += b
            acc[1] += b * rd
            acc[2] += b * rf
            acc[3] += b * rw
        means = {cls: (a[1] / a[0], a[2] / a[0], a[3] / a[0]) for cls, a in sums.items()}

        tot_b = tot_d = tot_f = tot_w = 0.0
        for cls, b, rd, rf, rw in covered:
            md, mf, mw = means[cls]
            w = b / (b + SHIP_NORM_SHRINK_BATTLES)
            tot_b += b
            tot_d += b * (w * rd + (1.0 - w) * md)
            tot_f += b * (w * rf + (1.0 - w) * mf)
            tot_w += b * (w * rw + (1.0 - w) * mw)
        ship_norm = _normalize_pr_ratios(tot_d / tot_b, tot_f / tot_b, tot_w / tot_b)

    return ShipNormalizedPRResult(
        ship_norm_pr=ship_norm,
        classic_pr=classic,
        total_ships=len(rows),
        exact_ships=exact,
        fallback_ships=fallback,
        unrated_ships=unrated,
        covered_battles=covered_battles,
        total_battles=total_battles,
    )


def impact_pr_from_composite(composite: float) -> int:
    """Map a rating-v2 composite ratio (1.0 = expected) onto the PR scale (1.0 -> 1150)."""
    return max(0, min(IMPACT_PR_MAX, int(round(1150.0 + 1500.0 * (composite - 1.0)))))
