"""Tests for PR calculation, stat diffing, and overview/recent builders."""

from __future__ import annotations

from typing import Any

import pytest

from wows_bot.db.repository import ShipMeta
from wows_bot.services.pr import (
    ExpectedShipValues,
    ShipNormalizedPRResult,
    calculate_pr_aggregate,
    calculate_pr_ship_normalized,
    calculate_pr_single_ship,
    classify_pr,
    impact_pr_from_composite,
)
from wows_bot.services.rating import (
    RATING_MODEL_VERSION,
    compute_career_impact_pr,
    compute_match_xp_context,
    is_afk_replay_row,
    predict_player_rating,
    rate_actual_match,
    rate_actual_match_v2,
    resolve_expected_values,
    resolve_expected_values_detailed,
)
from wows_bot.services.stats_builder import (
    build_player_overview,
    build_recent_stats_view,
    compact_ship_snapshot,
    compute_ship_deltas,
)


def _sample_meta() -> dict[int, ShipMeta]:
    return {
        4276041424: ShipMeta(
            ship_id=4276041424,
            name_en="Yamato",
            name_zh="大和",
            tier=10,
            ship_type="Battleship",
            nation="japan",
            is_premium=False,
            is_special=False,
            icon_small="",
            icon_medium="",
            icon_large="",
        ),
        4179506480: ShipMeta(
            ship_id=4179506480,
            name_en="Halland",
            name_zh="哈兰",
            tier=10,
            ship_type="Destroyer",
            nation="europe",
            is_premium=False,
            is_special=False,
            icon_small="",
            icon_medium="",
            icon_large="",
        ),
    }


def _sample_expected() -> dict[int, ExpectedShipValues]:
    return {
        4276041424: ExpectedShipValues(4276041424, average_damage=95000.0, average_frags=0.95, win_rate=50.0),
        4179506480: ExpectedShipValues(4179506480, average_damage=58000.0, average_frags=0.80, win_rate=51.0),
    }


def test_pr_exact_expected_is_1150() -> None:
    exp = _sample_expected()[4276041424]
    # Exact server average => nDmg=1, nFrags=1, nWins=1 => 700+300+150 = 1150
    pr = calculate_pr_single_ship(10, 950_000, 9.5, 5.0, exp)
    assert abs(pr - 1150.0) < 0.01
    rating = classify_pr(pr)
    assert rating.tier_key == "average"
    assert rating.value == 1150


def test_pr_aggregate_super_unicum() -> None:
    pr = calculate_pr_aggregate(
        [
            (4276041424, 10, 1_800_000, 20, 8),
            (4179506480, 10, 1_100_000, 18, 8),
        ],
        _sample_expected(),
    )
    assert pr > 2450
    assert classify_pr(pr).tier_key == "super_unicum"


def test_compute_ship_deltas_single_and_multi() -> None:
    old = {
        4276041424: {
            "pvp_div2": {
                "battles": 100,
                "wins": 60,
                "survived_battles": 50,
                "damage_dealt": 10_000_000,
                "frags": 120,
                "xp": 180_000,
                "damage_scouting": 2_000_000,
                "art_agro": 80_000_000,
                "torpedo_agro": 10_000_000,
                "planes_killed": 400,
                "main_hits": 2000,
                "main_shots": 6000,
            }
        }
    }
    new = {
        4276041424: {
            "pvp_div2": {
                "battles": 101,
                "wins": 61,
                "survived_battles": 51,
                "damage_dealt": 10_165_000,
                "frags": 123,
                "xp": 182_450,
                "damage_scouting": 2_045_000,
                "art_agro": 81_200_000,
                "torpedo_agro": 10_100_000,
                "planes_killed": 407,
                "main_hits": 2032,
                "main_shots": 6090,
            }
        }
    }

    deltas = compute_ship_deltas(
        realm="na",
        account_id=1001,
        nickname="AdmiralA",
        clan_tag="TEST",
        battle_time=1_750_000_000,
        old_snapshots=old,
        new_snapshots=new,
        ships_meta=_sample_meta(),
        expected_map=_sample_expected(),
    )
    assert len(deltas) == 1
    d = deltas[0]
    assert d.battle_type == "pvp_div2"
    assert d.battles_delta == 1
    assert d.wins_delta == 1
    assert d.damage_delta == 165_000
    assert d.frags_delta == 3
    assert d.xp_delta == 2_450
    assert d.potential_delta == 1_300_000
    assert d.pr_value > 2000


def test_overview_and_recent_builders() -> None:
    ship_entry = {
        "ship_id": 4276041424,
        "pvp": {
            "battles": 20,
            "wins": 13,
            "survived_battles": 10,
            "damage_dealt": 2_400_000,
            "frags": 26,
            "xp": 40_000,
            "main_battery": {"hits": 500, "shots": 1500},
            "max_damage_dealt": 210_000,
            "max_frags_battle": 5,
        },
        "pvp_solo": {
            "battles": 12,
            "wins": 7,
            "survived_battles": 6,
            "damage_dealt": 1_400_000,
            "frags": 15,
            "xp": 24_000,
        },
    }
    overview = build_player_overview(
        realm="na",
        account_info={"account_id": 1001, "nickname": "AdmiralA", "last_battle_time": 1_750_000_000},
        ships_stats=[ship_entry],
        clan_info={"tag": "ESX", "name": "Edward Server"},
        ships_meta=_sample_meta(),
        expected_map=_sample_expected(),
        lang="zh",
    )
    assert overview["pvp"]["battles"] == 20
    assert overview["pvp"]["avg_damage"] == 120_000
    assert overview["top_ships"][0]["name"] == "大和"

    cur_snap = {4276041424: compact_ship_snapshot(ship_entry)}
    base_snap = {
        4276041424: {
            "pvp": {
                "battles": 15,
                "wins": 9,
                "survived_battles": 7,
                "damage_dealt": 1_700_000,
                "frags": 18,
                "xp": 30_000,
            }
        }
    }
    recent = build_recent_stats_view(
        realm="na",
        account_id=1001,
        nickname="AdmiralA",
        clan_tag="ESX",
        days=7,
        since_date="2026-11-15",
        current_snapshots=cur_snap,
        baseline_ships=base_snap,
        ships_meta=_sample_meta(),
        expected_map=_sample_expected(),
        lang="zh",
    )
    assert recent is not None
    assert recent["summary"]["battles"] == 5
    assert recent["summary"]["avg_damage"] == 140_000


# --- Ship-normalized PR ----------------------------------------------------------------------

YAMATO, HALLAND = 4276041424, 4179506480


def test_ship_normalized_pr_matches_classic_at_expected_values() -> None:
    res = calculate_pr_ship_normalized(
        [(YAMATO, 50, 50 * 95000.0, 50 * 0.95, 25.0), (HALLAND, 50, 50 * 58000.0, 50 * 0.80, 25.5)],
        _sample_expected(),
    )
    assert isinstance(res, ShipNormalizedPRResult)
    assert res.ship_norm_pr == pytest.approx(1150.0)
    assert res.classic_pr == pytest.approx(1150.0)
    assert (res.total_ships, res.exact_ships, res.fallback_ships, res.unrated_ships) == (2, 2, 0, 0)
    assert res.covered_battles == res.total_battles == 100


def test_ship_normalized_pr_weights_battles_not_expected_damage() -> None:
    # Strong DD (2.0x damage) + weak BB (0.8x), same battle counts. Classic PR lets the BB's bigger
    # expected damage drown the DD; ship-normalized gives each battle the same weight.
    rows = [(HALLAND, 100, 100 * 58000.0 * 2.0, 80.0, 51.0), (YAMATO, 100, 100 * 95000.0 * 0.8, 95.0, 50.0)]
    res = calculate_pr_ship_normalized(rows, _sample_expected())
    assert res.classic_pr == pytest.approx(calculate_pr_aggregate(rows, _sample_expected()))
    # r_dmg: classic = 19.2M / 15.3M = 1.255; normalized = (2.0 + 0.8) / 2 = 1.4
    assert res.ship_norm_pr - res.classic_pr == pytest.approx(700 * (1.4 - 19.2 / 15.3) / 0.6, rel=1e-6)
    assert res.ship_norm_pr > res.classic_pr + 150


def test_ship_normalized_pr_shrinks_small_samples_toward_class_mean() -> None:
    exp = {
        1: ExpectedShipValues(1, 50000.0, 1.0, 50.0),
        2: ExpectedShipValues(2, 50000.0, 1.0, 50.0),
    }
    classes = {1: "Destroyer", 2: "Destroyer"}
    # Ship 2: a single 5x-damage battle. Unshrunk, it would add (5 - 1) / 101 to R_dmg.
    rows = [(1, 100, 100 * 50000.0, 100.0, 50.0), (2, 1, 250000.0, 1.0, 0.5)]
    res = calculate_pr_ship_normalized(rows, exp, ship_classes=classes)
    mean_d = (100 * 1.0 + 1 * 5.0) / 101
    w1, w2 = 100 / 120, 1 / 21
    shrunk = (100 * (w1 * 1.0 + (1 - w1) * mean_d) + 1 * (w2 * 5.0 + (1 - w2) * mean_d)) / 101
    assert res.ship_norm_pr == pytest.approx(700 * (shrunk - 0.4) / 0.6 + 300 + 150)
    unshrunk = 700 * (mean_d - 0.4) / 0.6 + 300 + 150
    assert res.ship_norm_pr < unshrunk


def test_ship_normalized_pr_counts_fallback_and_unrated_ships() -> None:
    exp = _sample_expected()
    fallback_ship, unknown_ship = 111, 222

    def resolver(ship_id: int) -> ExpectedShipValues | None:
        return ExpectedShipValues(ship_id, 40000.0, 0.7, 50.0) if ship_id == fallback_ship else None

    rows = [
        (YAMATO, 10, 950_000.0, 9.5, 5.0),
        (fallback_ship, 20, 800_000.0, 14.0, 10.0),
        (unknown_ship, 30, 1.0, 0.0, 0.0),
        (HALLAND, 0, 0.0, 0.0, 0.0),  # no battles: ignored entirely
    ]
    res = calculate_pr_ship_normalized(rows, exp, fallback_resolver=resolver)
    assert (res.total_ships, res.exact_ships, res.fallback_ships, res.unrated_ships) == (3, 1, 1, 1)
    assert (res.covered_battles, res.total_battles) == (30, 60)
    assert res.ship_norm_pr == pytest.approx(1150.0)
    no_resolver = calculate_pr_ship_normalized(rows, exp)
    assert (no_resolver.fallback_ships, no_resolver.unrated_ships, no_resolver.covered_battles) == (0, 2, 10)
    empty = calculate_pr_ship_normalized([(unknown_ship, 5, 1.0, 0.0, 0.0)], exp)
    assert empty.ship_norm_pr == 0.0 and empty.classic_pr == 0.0


def test_impact_pr_from_composite_mapping() -> None:
    assert impact_pr_from_composite(1.0) == 1150
    assert impact_pr_from_composite(1.4) == 1750
    assert impact_pr_from_composite(0.0) == 0
    assert impact_pr_from_composite(-3.0) == 0
    assert impact_pr_from_composite(10.0) == 3500


# --- Rating v2 -------------------------------------------------------------------------------

DD, BB, CA = 4179506480, 4276041424, 3001
_V2_EXPECTED = {
    DD: ExpectedShipValues(DD, 42000.0, 0.72, 50.0),
    BB: ExpectedShipValues(BB, 86000.0, 0.80, 50.0),
}
_LOBBY = {"lobby_median_raw_xp": 1000.0, "short_game": False}


def _v2(ship_id: int, ship_type: str, **kw: Any) -> dict[str, Any]:
    args: dict[str, Any] = {
        "ship_id": ship_id,
        "tier": 10,
        "ship_type": ship_type,
        "battles_delta": 1,
        "wins_delta": 1,
        "damage_delta": 0,
        "frags_delta": 0,
        "spotting_delta": 0,
        "potential_delta": 0,
        "planes_delta": 0,
        "attribution_status": "exact",
        "predicted_rating": 5.0,
        "expected_map": _V2_EXPECTED,
        "ships_meta": _sample_meta(),
        "post_source": "replay",
        "duration_sec": 840,
        "match_xp_context": _LOBBY,
    }
    args.update(kw)
    return rate_actual_match_v2(**args)


def _avg_dd(**kw: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "raw_xp": 1000,
        "damage_delta": 42000,
        "frags_delta": 1,
        "spotting_delta": 36000,
        "potential_delta": 430000,
        "capture_points": 36.0,
        "life_time_sec": 546,
    }
    base.update(kw)
    return _v2(DD, "Destroyer", **base)


def test_rating_model_version_stays_v1_until_radar_wiring() -> None:
    assert RATING_MODEL_VERSION == "v1"


def test_resolve_expected_values_detailed_sources() -> None:
    meta = _sample_meta()
    exp = _sample_expected()
    assert resolve_expected_values_detailed(YAMATO, tier=10, ship_type="Battleship", expected_map=exp, ships_meta=meta)[1] == "wows_numbers_exact"
    ev, src = resolve_expected_values_detailed(999, tier=10, ship_type="Battleship", expected_map=exp, ships_meta=meta)
    assert src == "tier_class_median" and ev.average_damage == 95000.0
    ev, src = resolve_expected_values_detailed(999, tier=10, ship_type="Battleship", expected_map={}, ships_meta=meta)
    assert src == "prior_fallback" and ev.average_damage > 0
    assert resolve_expected_values(999, tier=10, ship_type="Battleship", expected_map={}, ships_meta=meta)[1] is True
    assert resolve_expected_values(YAMATO, tier=10, ship_type="Battleship", expected_map=exp, ships_meta=meta)[1] is False


def test_predict_player_rating_breakdown_adds_v2_keys() -> None:
    out = predict_player_rating(
        ship_id=YAMATO,
        tier=10,
        ship_type="Battleship",
        hidden_profile=False,
        account_battles=3000,
        account_wr=55.0,
        account_pr=1600.0,
        ship_stats={"battles": 50, "win_rate": 56.0, "avg_damage": 100000.0, "avg_frags": 1.0},
        class_tier_stats=None,
        expected_map=_sample_expected(),
        ships_meta=_sample_meta(),
    )
    bd = out["breakdown"]
    assert bd["model_version"] == "v2" and bd["expected_source"] == "wows_numbers_exact"
    assert (bd["expected_damage"], bd["expected_frags"], bd["expected_wr"]) == (95000.0, 0.95, 50.0)
    for legacy in ("account_score", "context_score", "ship_score", "ship_weight", "recent_adj", "expected_fallback", "damage_ratio"):
        assert legacy in bd


def test_v2_case_a_average_replay_game_is_about_1150() -> None:
    out = _avg_dd()
    assert out["signal_tier"] == "replay_verified" and out["confidence"] == "high"
    assert 1100 <= out["actual_impact_pr"] <= 1250
    assert 4.6 <= out["actual_rating"] <= 5.6
    assert out["actual_pr"] == out["actual_classic_pr"]
    assert out["expected_source"] == "wows_numbers_exact"
    bd = out["breakdown"]
    assert bd["model_version"] == "v2" and bd["impact_pr"] == out["actual_impact_pr"]
    assert {f["key"] for f in bd["factors"]} == {"X", "D", "K", "S", "O", "T", "A"}
    assert sum(f["weight"] for f in bd["factors"]) == pytest.approx(1.0, abs=1e-3)
    assert out["delta"] == pytest.approx(out["actual_rating"] - 5.0)


def test_v2_case_b_carry_and_case_c_potato() -> None:
    carry = _avg_dd(raw_xp=2100, damage_delta=110000, frags_delta=3, spotting_delta=70000, capture_points=180.0)
    potato = _avg_dd(raw_xp=450, damage_delta=9000, frags_delta=0, spotting_delta=5000, capture_points=0.0, life_time_sec=200, wins_delta=0)
    assert carry["actual_impact_pr"] >= 2100 and carry["actual_rating"] >= 8.5
    assert carry["performance_tag"] == "overperformer"
    assert potato["actual_impact_pr"] <= 500 and potato["actual_rating"] <= 3.0
    assert potato["performance_tag"] == "underperformer"


def test_v2_controlled_30k_dd_vs_30k_bb_separates_by_500_impact_pr() -> None:
    # Same 30k damage: the DD who spotted, capped and topped the XP board vs a BB that idled at range.
    dd = _v2(
        DD, "Destroyer", raw_xp=1600, damage_delta=30000, frags_delta=1, spotting_delta=40000,
        potential_delta=400000, capture_points=120.0, dropped_capture_points=40.0, life_time_sec=840,
    )
    bb = _v2(
        BB, "Battleship", raw_xp=650, damage_delta=30000, frags_delta=0, spotting_delta=3000,
        potential_delta=500000, life_time_sec=840,
    )
    assert dd["actual_impact_pr"] - bb["actual_impact_pr"] >= 500
    # Classic PR (damage/frags/wins only) can't tell the DD's game apart nearly as well.
    assert dd["actual_rating"] > bb["actual_rating"] + 3.0


def test_v2_short_blowout_scales_expectations_and_lowers_confidence() -> None:
    kw = {"raw_xp": 1000, "damage_delta": 30000, "frags_delta": 1, "spotting_delta": 20000, "potential_delta": 300000}
    full = _v2(DD, "Destroyer", duration_sec=840, life_time_sec=840, **kw)
    ctx = compute_match_xp_context(
        [{"account_db_id": i, "team_id": i % 2, "raw_xp": 1000, "xp": 1000, "damage": 1, "life_time_sec": 350} for i in range(4)],
        duration_sec=350,
    )
    assert ctx["short_game"] is True
    short = _v2(DD, "Destroyer", duration_sec=350, life_time_sec=350, match_xp_context=ctx, **kw)
    assert short["breakdown"]["time_factor"] == 0.5 and short["breakdown"]["short_game"] is True
    # The exported utility baselines, scaled by time_factor, reproduce the rating's S ratio in a short game.
    sb = short["breakdown"]
    s_short = next(f["ratio"] for f in sb["factors"] if f["key"] == "S")
    assert s_short == pytest.approx(min(2.5, 20000 / (sb["expected_spotting"] * sb["time_factor"])), rel=1e-2)
    assert sb["expected_potential"] == full["breakdown"]["expected_potential"]
    assert short["confidence"] == "medium"
    d_full = next(f["ratio"] for f in full["breakdown"]["factors"] if f["key"] == "D")
    d_short = next(f["ratio"] for f in short["breakdown"]["factors"] if f["key"] == "D")
    assert d_short == pytest.approx(2 * d_full, rel=1e-3)
    assert short["actual_impact_pr"] > full["actual_impact_pr"]


def test_v2_afk_rows_excluded_from_lobby_and_get_no_verdict() -> None:
    afk = {"account_db_id": 9, "team_id": 0, "raw_xp": 40, "xp": 40, "damage": 0, "life_time_sec": 30}
    assert is_afk_replay_row(afk)
    assert is_afk_replay_row({"damage": 5000, "raw_xp": 900, "life_time_sec": 800, "is_leaver": 1})
    assert not is_afk_replay_row({"damage": 0, "raw_xp": 400, "life_time_sec": 60})
    assert not is_afk_replay_row({"damage": 0, "raw_xp": 100, "life_time_sec": 300})

    rows = [
        {"account_db_id": 1, "team_id": 0, "raw_xp": 800, "xp": 800, "damage": 10, "life_time_sec": 600, "ship_id": DD},
        {"account_db_id": 2, "team_id": 0, "raw_xp": 1200, "xp": 1800, "damage": 10, "life_time_sec": 600, "ship_id": BB},
        {"account_db_id": 3, "team_id": 1, "raw_xp": 1000, "xp": 1000, "damage": 10, "life_time_sec": 600, "ship_id": BB},
        {"account_db_id": 4, "team_id": 1, "raw_xp": 1000, "xp": 1000, "damage": 10, "life_time_sec": 600},
        afk,
    ]
    ctx = compute_match_xp_context(rows, ships_meta=_sample_meta(), duration_sec=900)
    assert ctx["valid_xp_count"] == 4
    assert ctx["lobby_median_raw_xp"] == 1000.0
    assert (ctx["lobby_p25_raw_xp"], ctx["lobby_p75_raw_xp"]) == (950.0, 1050.0)
    assert ctx["team_medians_raw_xp"] == {"0": 1000.0, "1": 1000.0}
    assert ctx["match_rank_by_account"] == {2: 1, 3: 2, 4: 2, 1: 4, 9: 5}
    assert ctx["team_rank_by_account"] == {2: 1, 1: 2, 9: 3, 3: 1, 4: 1}
    assert (ctx["min_tier"], ctx["max_tier"], ctx["match_top_tier"]) == (10, 10, 10)
    assert ctx["short_game"] is False

    out = _v2(DD, "Destroyer", raw_xp=40, damage_delta=0, life_time_sec=30, is_afk=True, wins_delta=0)
    assert out["delta"] is None and out["performance_tag"] is None
    assert out["confidence"] == "low" and out["breakdown"]["is_afk"] is True


def test_v2_tier_b_api_fallback_drops_xp_and_renormalizes() -> None:
    kw = {"damage_delta": 42000, "frags_delta": 1, "spotting_delta": 36000, "potential_delta": 430000, "survived": True}
    api = _v2(DD, "Destroyer", post_source="wg_api", match_xp_context=None, duration_sec=None, **kw)
    assert api["signal_tier"] == "api_exact" and api["confidence"] == "medium"
    keys = {f["key"] for f in api["breakdown"]["factors"]}
    assert "X" not in keys and "O" not in keys  # no capture data -> objective weight redistributed
    assert sum(f["weight"] for f in api["breakdown"]["factors"]) == pytest.approx(1.0, abs=1e-3)
    assert api["breakdown"]["time_factor"] == 1.0

    with_obj = _v2(DD, "Destroyer", post_source="wg_api", match_xp_context=None, capture_points=60.0, **kw)
    assert "O" in {f["key"] for f in with_obj["breakdown"]["factors"]}

    # Replay without usable raw XP / lobby median also falls back to Tier B.
    no_xp = _v2(DD, "Destroyer", raw_xp=None, **kw)
    low_lobby = _v2(DD, "Destroyer", raw_xp=900, match_xp_context={"lobby_median_raw_xp": 50.0}, **kw)
    assert no_xp["signal_tier"] == low_lobby["signal_tier"] == "api_exact"

    diluted = _v2(
        DD, "Destroyer", post_source="wg_api", attribution_status="diluted", battles_delta=3, wins_delta=2,
        damage_delta=126000, frags_delta=3, spotting_delta=108000, potential_delta=1290000,
    )
    assert diluted["signal_tier"] == "api_diluted" and diluted["confidence"] == "low"
    assert diluted["delta"] is None and diluted["performance_tag"] is None
    assert 900 <= diluted["actual_impact_pr"] <= 1400

    cv = _v2(BB, "AirCarrier", post_source="wg_api", **kw)
    assert cv["confidence"] == "low"

    hidden = _v2(DD, "Destroyer", battles_delta=0)
    assert hidden["actual_rating"] is None and hidden["actual_impact_pr"] is None and hidden["actual_pr"] == 0


def test_v2_expected_fallback_boosts_xp_weight() -> None:
    out = _v2(CA, "Cruiser", raw_xp=1500, damage_delta=60000, frags_delta=1, expected_map={})
    assert out["expected_source"] == "prior_fallback" and out["confidence"] == "medium"
    weights = {f["key"]: f["weight"] for f in out["breakdown"]["factors"]}
    assert weights["X"] == pytest.approx(0.55)
    assert sum(w for k, w in weights.items() if k != "X") == pytest.approx(0.45, abs=1e-3)
    # Proportions among the other factors are preserved (Cruiser D:K = 0.24:0.10).
    assert weights["D"] / weights["K"] == pytest.approx(2.4, rel=1e-3)


def test_v2_empirical_xp_baseline_blends_and_team_damage_penalizes() -> None:
    base = _avg_dd(raw_xp=1200)
    emp = _avg_dd(raw_xp=1200, empirical_xp_baselines={"ship_expected_raw_xp": 1500.0, "cohort_samples": 60})
    x_base = next(f["ratio"] for f in base["breakdown"]["factors"] if f["key"] == "X")
    x_emp = next(f["ratio"] for f in emp["breakdown"]["factors"] if f["key"] == "X")
    assert x_base == pytest.approx(1.2)
    assert x_emp == pytest.approx(0.5 * 1.2 + 0.5 * 0.8)  # alpha = min(0.5, 60/120)
    few = _avg_dd(raw_xp=1200, empirical_xp_baselines={"ship_expected_raw_xp": 1500.0, "cohort_samples": 10})
    assert next(f["ratio"] for f in few["breakdown"]["factors"] if f["key"] == "X") == pytest.approx(1.2)

    tk = _avg_dd(team_damage=50000)
    assert tk["breakdown"]["team_damage_penalty"] == pytest.approx(0.1)
    assert tk["actual_impact_pr"] == pytest.approx(_avg_dd()["actual_impact_pr"] - 150, abs=1)


def test_legacy_rate_actual_match_unchanged_shape() -> None:
    out = rate_actual_match(
        ship_id=DD, tier=10, ship_type="Destroyer", battles_delta=1, wins_delta=1, damage_delta=42000,
        frags_delta=1, spotting_delta=36000, potential_delta=430000, planes_delta=0, attribution_status="exact",
        predicted_rating=5.0, expected_map=_V2_EXPECTED, ships_meta=_sample_meta(),
    )
    assert set(out) == {"actual_rating", "tier_key", "color", "delta", "performance_tag", "actual_pr", "confidence", "breakdown"}


def test_compute_career_impact_pr() -> None:
    res = compute_career_impact_pr(replay_impact_prs=[(1800.0, 1.0)] * 10 + [(600.0, 0.5)] * 2, api_impact_prs=[1200.0] * 5, ship_norm_pr=1300.0)
    num = 1800 * 10 + 600 * 0.5 * 2 + 0.6 * 1200 * 5 + 30 * 1300
    den = 10 + 1 + 0.6 * 5 + 30
    assert res == {"impact_pr": round(num / den), "replay_battles": 12, "api_battles": 5, "provisional": True}
    assert compute_career_impact_pr(replay_impact_prs=[], api_impact_prs=[], ship_norm_pr=1234.0)["impact_pr"] == 1234
    big = compute_career_impact_pr(replay_impact_prs=[(2000.0, 1.0)] * 270, api_impact_prs=[], ship_norm_pr=1000.0)
    assert big["provisional"] is False and big["impact_pr"] == 1900


def test_tiny_expected_frags_does_not_overflow_and_falls_back() -> None:
    from wows_bot.clients.pr_source import PRSourceClient

    parsed = PRSourceClient._parse_payload(
        {"data": {"1": {"average_damage_dealt": 50000, "average_frags": 1e-310, "win_rate": 50.0}}}
    )
    assert parsed == {}

    tiny = ExpectedShipValues(ship_id=DD, average_damage=42000.0, average_frags=1e-310, win_rate=50.0)
    assert calculate_pr_single_ship(1, 30000, 1, 1, tiny) == 0.0
    out = _avg_dd(expected_map={DD: tiny})
    assert out["expected_source"] != "wows_numbers_exact"
    assert out["actual_classic_pr"] >= 0


def test_tier_a_requires_min_lobby_count_and_verified_xp() -> None:
    small_ctx = {**_LOBBY, "valid_xp_count": 1}
    out_small = _avg_dd(match_xp_context=small_ctx)
    assert out_small["signal_tier"] == "api_exact"

    unverified_ctx = {**_LOBBY, "xp_verified": False}
    out_unverified = _avg_dd(match_xp_context=unverified_ctx)
    assert out_unverified["signal_tier"] == "api_exact"


def test_v2_breakdown_exposes_utility_baselines_matching_the_ratios() -> None:
    kw = {"raw_xp": 1000, "damage_delta": 30000, "frags_delta": 1, "spotting_delta": 20000, "potential_delta": 300000}
    out = _v2(DD, "Destroyer", duration_sec=840, life_time_sec=840, **kw)
    bd = out["breakdown"]
    assert bd["expected_spotting"] > 0 and bd["expected_potential"] > 0
    s_ratio = next(f["ratio"] for f in bd["factors"] if f["key"] == "S")
    assert s_ratio == pytest.approx(min(2.5, 20000 / (bd["expected_spotting"] * bd["time_factor"])), rel=1e-2)


def test_v2_breakdown_exposes_only_single_ship_expected_raw_xp() -> None:
    # No single-ship XP data -> omitted (never falls back to class/ship-type).
    no_ship = _avg_dd(
        raw_xp=1200,
        empirical_xp_baselines={
            "ship_expected_raw_xp": 1150.0,
            "cohort_samples": 120,
            "cohort_is_ship": False,
        },
    )
    assert "expected_raw_xp" not in no_ship["breakdown"]

    # Vortex single-ship aggregated original_exp baseline (>= 2 players or >= 30 battles).
    vortex_only = _avg_dd(
        raw_xp=1200,
        population_baselines={
            DD: {
                "sample_players": 4.0,
                "total_battles": 80.0,
                "avg_spotting": 40000.0,
                "avg_potential": 500000.0,
                "avg_planes": 2.0,
                "avg_survival": 0.4,
                "xp_sample_players": 4.0,
                "xp_total_battles": 80.0,
                "avg_raw_xp": 1180.0,
                "avg_base_xp": 1475.0,
            }
        },
    )
    assert vortex_only["breakdown"]["expected_raw_xp"] == pytest.approx(1180.0)
    assert vortex_only["breakdown"]["expected_raw_xp_source"] == "ship_vortex"

    # Single-ship replay empirical baseline blends smoothly with Vortex when both exist.
    both = _avg_dd(
        raw_xp=1200,
        empirical_xp_baselines={
            "ship_expected_raw_xp": 1300.0,
            "cohort_samples": 60,
            "cohort_is_ship": True,
        },
        population_baselines={
            DD: {
                "sample_players": 4.0,
                "total_battles": 80.0,
                "avg_spotting": 40000.0,
                "avg_potential": 500000.0,
                "avg_planes": 2.0,
                "avg_survival": 0.4,
                "xp_sample_players": 4.0,
                "xp_total_battles": 80.0,
                "avg_raw_xp": 1100.0,
                "avg_base_xp": 1375.0,
            }
        },
    )
    assert both["breakdown"]["expected_raw_xp"] == pytest.approx(1200.0)  # w = 60/120 = 0.5
    assert both["breakdown"]["expected_raw_xp_source"] == "ship_empirical"


def test_recent_stats_uses_rating_v2_and_overlays_postgame_scores() -> None:
    clausewitz_id, libertad_id, piemonte_id = 33001, 33002, 33003
    meta = {
        clausewitz_id: ShipMeta(clausewitz_id, "Clausewitz", "克劳塞维茨", 11, "Cruiser", "germany", False, True, "", "", ""),
        libertad_id: ShipMeta(libertad_id, "Libertad", "自由", 10, "Battleship", "pan_america", False, False, "", "", ""),
        piemonte_id: ShipMeta(piemonte_id, "Piemonte", "皮埃蒙特", 11, "Cruiser", "italy", False, True, "", "", ""),
    }
    expected = {
        clausewitz_id: ExpectedShipValues(clausewitz_id, 78_000.0, 0.72, 50.0),
        libertad_id: ExpectedShipValues(libertad_id, 95_000.0, 0.85, 50.0),
        piemonte_id: ExpectedShipValues(piemonte_id, 98_000.0, 0.85, 50.0),
    }
    cur_snaps = {
        clausewitz_id: {
            "pvp": {
                "battles": 1, "wins": 1, "survived_battles": 1,
                "damage_dealt": 139_198, "frags": 3, "xp": 3_492,
                "damage_scouting": 2_300, "art_agro": 1_200_000, "torpedo_agro": 280_000, "planes_killed": 0,
            }
        },
        libertad_id: {
            "pvp": {
                "battles": 1, "wins": 0, "survived_battles": 0,
                "damage_dealt": 161_467, "frags": 2, "xp": 2_159,
                "damage_scouting": 20_000, "art_agro": 1_500_000, "torpedo_agro": 0, "planes_killed": 0,
            }
        },
        piemonte_id: {
            "pvp": {
                "battles": 2, "wins": 1, "survived_battles": 1,
                "damage_dealt": 281_444, "frags": 2, "xp": 4_980,
                "damage_scouting": 35_000, "art_agro": 2_100_000, "torpedo_agro": 100_000, "planes_killed": 2,
            }
        },
    }

    # 1. API-only Rating v2 baseline (no stored Post-Game scores yet)
    api_view = build_recent_stats_view(
        realm="na", account_id=1049454182, nickname="Player_1159465670", clan_tag="SQ8",
        days=7, since_date="2026-11-30", current_snapshots=cur_snaps, baseline_ships={},
        ships_meta=meta, expected_map=expected, lang="zh",
    )
    assert api_view is not None
    by_id = {s["ship_id"]: s for s in api_view["ships"]}
    # 1-game win with PR > 3000 must NOT inflate to 10.0 via fallback pr_to_rating + wr_to_rating
    assert by_id[clausewitz_id]["pr"] > 3000
    assert by_id[clausewitz_id]["impact_rating"] is not None
    assert by_id[clausewitz_id]["impact_rating"] < 9.5
    assert by_id[clausewitz_id]["impact_pr"] is not None
    # 0% WR ship gets proper Rating v2 (not inflated to 9.3 by skipping 0% WR)
    assert by_id[libertad_id]["win_rate"] == 0.0
    assert by_id[libertad_id]["impact_rating"] < by_id[clausewitz_id]["impact_rating"]
    assert api_view["summary"]["impact_rating"] < 9.5

    # 2. Full Post-Game score overlay matches desktop Post-Game scores identically
    cl_classic = by_id[clausewitz_id]["pr"]
    lib_classic = by_id[libertad_id]["pr"]
    postgame_scores = [
        {"ship_id": clausewitz_id, "mode": "pvp", "signal_tier": "replay_verified", "is_afk": 0,
         "actual_rating_v2": 8.9, "actual_impact_pr": 2317, "actual_classic_pr": cl_classic},
        {"ship_id": libertad_id, "mode": "pvp", "signal_tier": "replay_verified", "is_afk": 0,
         "actual_rating_v2": 7.2, "actual_impact_pr": 1710, "actual_classic_pr": lib_classic},
        {"ship_id": piemonte_id, "mode": "pvp", "signal_tier": "replay_verified", "is_afk": 0,
         "actual_rating_v2": 8.0, "actual_impact_pr": 2050, "actual_classic_pr": 1800},
        {"ship_id": piemonte_id, "mode": "pvp", "signal_tier": "replay_verified", "is_afk": 0,
         "actual_rating_v2": 6.1, "actual_impact_pr": 1410, "actual_classic_pr": 1240},
    ]
    overlay_view = build_recent_stats_view(
        realm="na", account_id=1049454182, nickname="Player_1159465670", clan_tag="SQ8",
        days=7, since_date="2026-11-30", current_snapshots=cur_snaps, baseline_ships={},
        ships_meta=meta, expected_map=expected, lang="zh", match_scores=postgame_scores,
    )
    assert overlay_view is not None
    ov_by_id = {s["ship_id"]: s for s in overlay_view["ships"]}
    assert ov_by_id[clausewitz_id]["impact_rating"] == pytest.approx(8.9)
    assert ov_by_id[clausewitz_id]["impact_pr"] == 2317
    assert ov_by_id[libertad_id]["impact_rating"] == pytest.approx(7.2)
    assert ov_by_id[libertad_id]["impact_pr"] == 1710
    assert ov_by_id[piemonte_id]["impact_rating"] == pytest.approx(7.05)
    assert ov_by_id[piemonte_id]["impact_pr"] == 1730
    assert overlay_view["summary"]["impact_rating"] == pytest.approx((8.9 + 7.2 + 2 * 7.05) / 4, abs=0.01)

    # 3. Partial coverage (1 of 2 battles recorded) blends 50/50 with Rating v2 API baseline
    partial_view = build_recent_stats_view(
        realm="na", account_id=1049454182, nickname="Player_1159465670", clan_tag="SQ8",
        days=7, since_date="2026-11-30", current_snapshots=cur_snaps, baseline_ships={},
        ships_meta=meta, expected_map=expected, lang="zh",
        match_scores=[postgame_scores[2]],
    )
    assert partial_view is not None
    p_piemonte = next(s for s in partial_view["ships"] if s["ship_id"] == piemonte_id)
    expected_blend = round(0.5 * 8.0 + 0.5 * by_id[piemonte_id]["impact_rating"], 2)
    assert p_piemonte["impact_rating"] == pytest.approx(expected_blend)

    # 4. Stale pre-snapshot single-battle row with mismatched classic PR is ignored
    stale_view = build_recent_stats_view(
        realm="na", account_id=1049454182, nickname="Player_1159465670", clan_tag="SQ8",
        days=7, since_date="2026-11-30", current_snapshots=cur_snaps, baseline_ships={},
        ships_meta=meta, expected_map=expected, lang="zh",
        match_scores=[
            {"ship_id": clausewitz_id, "mode": "pvp", "signal_tier": "replay_verified", "is_afk": 0,
             "actual_rating_v2": 4.1, "actual_impact_pr": 900, "actual_classic_pr": 950},
        ],
    )
    assert stale_view is not None
    s_clausewitz = next(s for s in stale_view["ships"] if s["ship_id"] == clausewitz_id)
    assert s_clausewitz["impact_rating"] == pytest.approx(by_id[clausewitz_id]["impact_rating"])


def test_ship_stats_modes_include_rating_v2_and_pr_only_fallback() -> None:
    from wows_bot.config import Settings
    from wows_bot.i18n import I18n
    from wows_bot.services.rating import impact_pr_to_rating_v2
    from wows_bot.services.renderer import CardRenderer
    from wows_bot.services.stats_builder import build_ship_stats

    ship = ShipMeta(33001, "Clausewitz", "克劳塞维茨", 11, "Cruiser", "germany", False, True, "", "", "")
    expected = {33001: ExpectedShipValues(33001, 78_000.0, 0.72, 50.0)}
    bucket = {
        "battles": 1, "wins": 1, "survived_battles": 1,
        "damage_dealt": 139_198, "frags": 3, "xp": 3_492,
        "damage_scouting": 2_300, "art_agro": 1_200_000, "torpedo_agro": 280_000, "planes_killed": 0,
        "main_battery": {"hits": 120, "shots": 280},
    }
    stats = build_ship_stats(
        entry={"ship_id": 33001, "pvp": bucket, "pvp_solo": bucket},
        ship=ship, expected_map=expected, ships_meta={33001: ship},
    )
    assert stats["modes"]["pvp_solo"]["impact_rating"] == pytest.approx(stats["pvp"]["impact_rating"])
    assert stats["modes"]["pvp_solo"]["impact_rating"] < 9.5

    # Post-Game score overlay applies identically to pvp and matching single-submode pvp_solo
    stats_ov = build_ship_stats(
        entry={"ship_id": 33001, "pvp": bucket, "pvp_solo": bucket},
        ship=ship, expected_map=expected, ships_meta={33001: ship},
        match_scores=[
            {"ship_id": 33001, "mode": "pvp", "signal_tier": "replay_verified", "is_afk": 0,
             "actual_rating_v2": 8.9, "actual_impact_pr": 2317, "actual_classic_pr": 3621, "played_at": 1000},
        ],
    )
    assert stats_ov["pvp"]["impact_rating"] == pytest.approx(8.9)
    assert stats_ov["pvp"]["impact_pr"] == 2317
    assert stats_ov["modes"]["pvp_solo"]["impact_rating"] == pytest.approx(8.9)
    assert stats_ov["modes"]["pvp_solo"]["impact_pr"] == 2317

    # Zero Impact PR is preserved explicitly (never treated as missing)
    stats_zero = build_ship_stats(
        entry={"ship_id": 33001, "pvp": bucket, "pvp_solo": bucket},
        ship=ship, expected_map=expected, ships_meta={33001: ship},
        match_scores=[
            {"ship_id": 33001, "mode": "pvp", "signal_tier": "replay_verified", "is_afk": 0,
             "actual_rating_v2": 0.9, "actual_impact_pr": 0, "actual_classic_pr": 3621, "played_at": 1000},
        ],
    )
    assert stats_zero["pvp"]["impact_pr"] == 0
    assert stats_zero["pvp"]["impact_rating"] == pytest.approx(0.9)

    assert impact_pr_to_rating_v2(1150) == pytest.approx(5.0)
    assert impact_pr_to_rating_v2(2317) == pytest.approx(8.9, abs=0.05)

    settings = Settings()
    renderer = CardRenderer(settings, I18n(settings.locales_dir, default_lang="zh"))
    rfp = renderer._jinja.filters["rating_from_pr"]
    # PR-only fallback matches backend pr_to_rating regardless of optional wr argument
    assert rfp(1100, 0.0) == pytest.approx(5.0)
    assert rfp(1550, 0.0) == pytest.approx(7.0)
    assert rfp(2450, 100.0) == pytest.approx(9.6)
    assert rfp(2304, 0.0) == pytest.approx(rfp(2304, None))

    # Verify recent_summary.html renders Rating v2 impact_rating + impact_pr with WN sublabel
    recent_view = build_recent_stats_view(
        realm="na", account_id=1049454182, nickname="Player_1159465670", clan_tag="SQ8",
        days=7, since_date="2026-11-30",
        current_snapshots={33001: {"pvp": bucket}},
        baseline_ships={},
        ships_meta={33001: ship},
        expected_map=expected,
        lang="zh",
        match_scores=[
            {"ship_id": 33001, "mode": "pvp", "signal_tier": "replay_verified", "is_afk": 0,
             "actual_rating_v2": 8.9, "actual_impact_pr": 2317, "actual_classic_pr": 3621},
        ],
    )
    assert recent_view is not None
    html = renderer.render_html("recent_summary.html", {"view": recent_view}, lang="zh")
    assert "8.9" in html
    assert "2317" in html
    assert "WN 3621" in html
    assert "10.0" not in html


def test_player_overview_unifies_rating_v2_modes_top_ships_and_dedup_overlay() -> None:
    from wows_bot.config import Settings
    from wows_bot.i18n import I18n
    from wows_bot.services.renderer import CardRenderer
    from wows_bot.services.stats_builder import build_player_overview

    cl_id, mix_id, rk_id = 33001, 33002, 33003
    meta = {
        cl_id: ShipMeta(cl_id, "Clausewitz", "克劳塞维茨", 11, "Cruiser", "germany", False, True, "", "", ""),
        mix_id: ShipMeta(mix_id, "Libertad", "自由", 10, "Battleship", "pan_america", False, False, "", "", ""),
        rk_id: ShipMeta(rk_id, "Smolensk", "斯摩棱斯克", 10, "Cruiser", "ussr", False, False, "", "", ""),
    }
    expected = {
        cl_id: ExpectedShipValues(cl_id, 78_000.0, 0.72, 50.0),
        mix_id: ExpectedShipValues(mix_id, 95_000.0, 0.85, 50.0),
        rk_id: ExpectedShipValues(rk_id, 82_000.0, 0.80, 50.0),
    }
    cl_bucket = {
        "battles": 1, "wins": 1, "survived_battles": 1,
        "damage_dealt": 139_198, "frags": 3, "xp": 3_492,
        "damage_scouting": 2_300, "art_agro": 1_200_000, "torpedo_agro": 280_000, "planes_killed": 0,
    }
    mix_pvp = {
        "battles": 2, "wins": 1, "survived_battles": 1,
        "damage_dealt": 240_000, "frags": 2, "xp": 4_000,
        "damage_scouting": 25_000, "art_agro": 2_200_000, "torpedo_agro": 0, "planes_killed": 0,
    }
    mix_solo = {**mix_pvp, "battles": 1, "wins": 1, "damage_dealt": 130_000, "frags": 1}
    mix_div2 = {**mix_pvp, "battles": 1, "wins": 0, "damage_dealt": 110_000, "frags": 1}
    rk_bucket = {
        "battles": 1, "wins": 1, "survived_battles": 1,
        "damage_dealt": 120_000, "frags": 2, "xp": 2_500,
        "damage_scouting": 15_000, "art_agro": 800_000, "torpedo_agro": 0, "planes_killed": 4,
    }
    ships_stats = [
        {"ship_id": cl_id, "pvp": cl_bucket, "pvp_solo": cl_bucket},
        {"ship_id": mix_id, "pvp": mix_pvp, "pvp_solo": mix_solo, "pvp_div2": mix_div2},
        {"ship_id": rk_id, "rank_solo": rk_bucket},
    ]
    rk_classic = round(calculate_pr_single_ship(1, 120_000, 2, 1, expected[rk_id]))
    # Include paired replay_verified + api_exact rows sharing the same roster_key to verify dedup
    match_scores = [
        {"ship_id": cl_id, "mode": "pvp", "signal_tier": "replay_verified", "is_afk": 0,
         "roster_key": "rk-cl", "arena_unique_id": 100, "played_at": 2000,
         "actual_rating_v2": 8.9, "actual_impact_pr": 2317, "actual_classic_pr": 3621},
        {"ship_id": cl_id, "mode": "pvp", "signal_tier": "api_exact", "is_afk": 0,
         "roster_key": "rk-cl", "arena_unique_id": 0, "played_at": 2010,
         "actual_rating_v2": 8.1, "actual_impact_pr": 2000, "actual_classic_pr": 3621},
        {"ship_id": mix_id, "mode": "pvp", "signal_tier": "replay_verified", "is_afk": 0,
         "roster_key": "rk-m1", "arena_unique_id": 101, "played_at": 1900,
         "actual_rating_v2": 7.4, "actual_impact_pr": 1800, "actual_classic_pr": 1500},
        {"ship_id": mix_id, "mode": "pvp", "signal_tier": "api_exact", "is_afk": 0,
         "roster_key": "rk-m1", "arena_unique_id": 0, "played_at": 1905,
         "actual_rating_v2": 5.0, "actual_impact_pr": 1150, "actual_classic_pr": 1500},
        {"ship_id": rk_id, "mode": "rank_solo", "signal_tier": "replay_verified", "is_afk": 0,
         "roster_key": "rk-rank", "arena_unique_id": 102, "played_at": 2100,
         "actual_rating_v2": 8.3, "actual_impact_pr": 2100, "actual_classic_pr": rk_classic},
    ]
    ov = build_player_overview(
        realm="na",
        account_info={"account_id": 1001, "nickname": "Admiral", "last_battle_time": 2100},
        ships_stats=ships_stats,
        clan_info={"tag": "SQ8", "name": "Squad"},
        ships_meta=meta,
        expected_map=expected,
        lang="zh",
        match_scores=match_scores,
    )
    by_id = {s["ship_id"]: s for s in ov["top_ships"]}
    # Clausewitz 1-battle top ship matches Post-Game 8.9 / 2317 (not 10.0)
    assert by_id[cl_id]["impact_rating"] == pytest.approx(8.9)
    assert by_id[cl_id]["impact_pr"] == 2317
    assert by_id[cl_id]["signal_tier"] == "replay_verified"
    assert by_id[cl_id]["matched_battles"] == 1
    # Libertad 2-battle ship only matched 1 unique battle after roster_key dedup -> partial coverage ("api_diluted")
    assert by_id[mix_id]["matched_battles"] == 1
    assert by_id[mix_id]["signal_tier"] == "api_diluted"
    # Modes have ship_norm_pr and Rating v2 impact_rating; rank_solo uses rank_solo score directly
    assert ov["modes"]["pvp_solo"]["ship_norm_pr"] > 0
    assert ov["modes"]["pvp_solo"]["impact_rating"] is not None
    assert ov["modes"]["pvp_div2"]["impact_rating"] is not None
    assert ov["modes"]["rank_solo"]["impact_rating"] == pytest.approx(8.3)
    # Hero pvp & class_summary use battle-weighted Rating v2
    expected_pvp = round((8.9 * 1 + by_id[mix_id]["impact_rating"] * 2) / 3, 2)
    assert ov["pvp"]["impact_rating"] == pytest.approx(expected_pvp)
    cruiser_row = next(c for c in ov["class_summary"] if c["ship_type"] == "Cruiser")
    assert cruiser_row["impact_rating"] == pytest.approx(8.9)

    # Render player_overview.html to confirm top_ships rating chip & modes render cleanly
    settings = Settings()
    renderer = CardRenderer(settings, I18n(settings.locales_dir, default_lang="zh"))
    html = renderer.render_html("player_overview.html", {"view": ov}, lang="zh")
    assert "8.9" in html
    assert "2317" in html
    assert "8.3" in html


def test_get_player_match_scores_filters_before_limit(tmp_path: Any) -> None:
    from wows_bot.db.accounts_repo import AccountsRepository
    from wows_bot.db.schema import DatabaseManager

    dbm = DatabaseManager(tmp_path / "scores_filter.db").open()
    try:
        accounts = AccountsRepository(dbm)
        rows = [
            {
                "realm": "na", "roster_key": f"rk-a-{i}", "arena_unique_id": 100 + i,
                "account_id": 42, "played_at": 2000 + i * 10, "ship_id": 111,
                "ship_type": "Cruiser", "tier": 10, "mode": "pvp",
                "signal_tier": "replay_verified", "actual_impact_pr": 1500, "actual_rating_v2": 6.5,
            }
            for i in range(5)
        ] + [
            {
                "realm": "na", "roster_key": "rk-b", "arena_unique_id": 99,
                "account_id": 42, "played_at": 1000, "ship_id": 222,
                "ship_type": "Destroyer", "tier": 10, "mode": "pvp",
                "signal_tier": "replay_verified", "actual_impact_pr": 2100, "actual_rating_v2": 8.5,
            },
            {
                "realm": "na", "roster_key": "rk-afk", "arena_unique_id": 150,
                "account_id": 42, "played_at": 3000, "ship_id": 222,
                "ship_type": "Destroyer", "tier": 10, "mode": "pvp",
                "signal_tier": "replay_verified", "actual_impact_pr": 0, "actual_rating_v2": 0.0,
                "is_afk": True,
            },
        ]
        accounts.upsert_player_match_scores(rows)
        # Filtering by ship_id & exclude_afk BEFORE LIMIT=1 returns the older non-AFK ship 222 row
        got = accounts.get_player_match_scores(
            "na", 42, mode="pvp", ship_id=222, exclude_afk=True, require_rating_v2=True, limit=1,
        )
        assert len(got) == 1
        assert got[0]["ship_id"] == 222
        assert got[0]["arena_unique_id"] == 99
    finally:
        dbm.close()


def test_deduplicate_match_scores_preserves_distinct_arenas_and_battle_level_afk() -> None:
    from wows_bot.services.stats_builder import deduplicate_match_scores

    rows = [
        # Two distinct replay battles with the SAME roster_key (e.g. rematch with identical lobby)
        {"ship_id": 111, "mode": "pvp", "signal_tier": "replay_verified", "is_afk": 0,
         "roster_key": "same-lobby", "arena_unique_id": 100, "played_at": 1000,
         "actual_rating_v2": 8.0, "actual_impact_pr": 2000},
        {"ship_id": 111, "mode": "pvp", "signal_tier": "replay_verified", "is_afk": 0,
         "roster_key": "same-lobby", "arena_unique_id": 200, "played_at": 2200,
         "actual_rating_v2": 6.0, "actual_impact_pr": 1400},
        # Paired radar API row for battle 200 -> suppressed by replay 200
        {"ship_id": 111, "mode": "pvp", "signal_tier": "api_exact", "is_afk": 0,
         "roster_key": "same-lobby", "arena_unique_id": 0, "played_at": 2210,
         "actual_rating_v2": 5.5, "actual_impact_pr": 1250},
        # AFK replay row + its paired radar API row (stored with is_afk=0) -> BOTH suppressed at battle level
        {"ship_id": 222, "mode": "pvp", "signal_tier": "replay_verified", "is_afk": 1,
         "roster_key": "afk-battle", "arena_unique_id": 300, "played_at": 3000,
         "actual_rating_v2": 0.0, "actual_impact_pr": 0},
        {"ship_id": 222, "mode": "pvp", "signal_tier": "api_exact", "is_afk": 0,
         "roster_key": "afk-battle", "arena_unique_id": 0, "played_at": 3015,
         "actual_rating_v2": 0.5, "actual_impact_pr": 100},
        # Distinct API-only rematch on the SAME ship and roster_key 20 minutes later -> MUST BE KEPT!
        {"ship_id": 222, "mode": "pvp", "signal_tier": "api_exact", "is_afk": 0,
         "roster_key": "afk-battle", "arena_unique_id": 0, "played_at": 4200,
         "actual_rating_v2": 7.8, "actual_impact_pr": 1900},
    ]
    deduped = deduplicate_match_scores(rows, mode="pvp", exclude_afk=True)
    assert [(r["ship_id"], r["arena_unique_id"], r["played_at"]) for r in deduped] == [
        (222, 0, 4200),
        (111, 200, 2200),
        (111, 100, 1000),
    ]


@pytest.mark.asyncio
async def test_replay_impact_uses_api_prior_and_cached_snapshot_ignores_later_score(tmp_path: Any) -> None:
    import time
    from unittest.mock import AsyncMock

    from wows_bot.db.accounts_repo import AccountsRepository
    from wows_bot.db.repository import Repository
    from wows_bot.db.schema import DatabaseManager
    from wows_bot.services.queries import QueryService

    dbm = DatabaseManager(tmp_path / "cached_overlay.db").open()
    try:
        # Exercise zstd-compressed radar_replay_results blobs (same as production history compaction)
        dbm.compact_history = True
        repo = Repository(dbm)
        accounts = AccountsRepository(dbm)
        sid = 33001
        aid = 9001
        ship = ShipMeta(sid, "Clausewitz", "克劳塞维茨", 11, "Cruiser", "germany", False, True, "", "", "")
        repo.upsert_ships([ship])
        repo.upsert_pr_expected_snapshot({sid: ExpectedShipValues(sid, 80_000.0, 0.80, 50.0)}, fetched_at=1000)

        # Hold a cached stats bundle fixed at t_cache (12:00) WITHOUT per-ship last_battle_time so
        # the paired api_exact row can ONLY be excluded by pairing with the unfinished replay BEFORE filtering.
        t_cache = int(time.time()) - 60
        bucket = {
            "battles": 1, "wins": 1, "survived_battles": 1,
            "damage_dealt": 80_000, "frags": 1, "xp": 1500,
            "damage_scouting": 26_000, "art_agro": 1_050_000, "torpedo_agro": 0, "planes_killed": 0,
        }
        repo.upsert_account_stats_cache(
            "na",
            aid,
            account_info={"account_id": aid, "nickname": "CachedCap", "last_battle_time": t_cache},
            ships_stats=[{"ship_id": sid, "pvp": bucket, "pvp_solo": bucket}],
            clan=None,
            fetched_at=t_cache,
        )
        repo.save_ship_snapshots(
            "na", aid, {}, last_battle_time=t_cache - 3600, daily_snapshot_date="2026-11-30"
        )

        # Battle started BEFORE fetch (11:55 = t_cache - 300) and finished AFTER fetch (12:08, dur=780s).
        later_classic = round(calculate_pr_single_ship(1, 80_000, 1, 1, ExpectedShipValues(sid, 80_000.0, 0.80, 50.0)))
        accounts.save_replay_results(
            roster_key="rk-inprogress",
            realm="na",
            arena_unique_id=500,
            match_started_at=t_cache - 300,
            game_build=1,
            constants_build=1,
            results={"duration_sec": 780},
        )
        accounts.upsert_player_match_scores([
            {
                "realm": "na", "roster_key": "rk-inprogress", "arena_unique_id": 500,
                "account_id": aid, "played_at": t_cache - 300, "ship_id": sid,
                "ship_type": "Cruiser", "tier": 11, "mode": "pvp",
                "signal_tier": "replay_verified", "actual_impact_pr": 2317,
                "actual_classic_pr": later_classic, "actual_rating_v2": 8.9,
            },
            # Paired arena-0 API row for the same unfinished match — must be suppressed by pairing
            # BEFORE snapshot filtering even without per-ship last_battle_time!
            {
                "realm": "na", "roster_key": "rk-inprogress", "arena_unique_id": 0,
                "account_id": aid, "played_at": t_cache - 295, "ship_id": sid,
                "ship_type": "Cruiser", "tier": 11, "mode": "pvp",
                "signal_tier": "api_exact", "actual_impact_pr": 2100,
                "actual_classic_pr": later_classic, "actual_rating_v2": 8.2,
            },
        ])

        wg = AsyncMock()
        qs = QueryService(repo=repo, accounts_repo=accounts, wg=wg, yuyuko_rank=AsyncMock())

        ov = await qs.get_player_overview("na", aid, lang="zh")
        sp = await qs.get_ship_stats("na", aid, "CachedCap", ship, lang="zh")
        rc = await qs.get_recent_stats("na", aid, "CachedCap", days=7, lang="zh")
        assert rc is not None

        # None of the 12:00 cached views should overlay the 12:02 battle onto their ship totals
        assert ov["top_ships"][0]["matched_battles"] == 0
        assert ov["top_ships"][0]["impact_rating"] == pytest.approx(ov["pvp"]["api_impact_rating"])
        assert sp["pvp"]["matched_battles"] == 0
        assert sp["pvp"]["impact_rating"] == pytest.approx(sp["pvp"]["api_impact_rating"])
        assert rc["ships"][0]["matched_battles"] == 0
        assert rc["ships"][0]["impact_rating"] == pytest.approx(rc["summary"]["api_impact_rating"])

        # And replay_impact deduplicates the paired rows (1 replay, 0 api) AND uses pre-overlay api prior!
        api_prior = ov["pvp"]["api_impact_rating"]
        expected_career_r = round((8.9 * 1 + api_prior * 30.0) / 31.0, 2)
        assert ov["replay_impact"]["replay_battles"] == 1
        assert ov["replay_impact"]["api_battles"] == 0
        assert ov["replay_impact"]["impact_rating"] == pytest.approx(expected_career_r)
        assert sp["replay_impact"]["impact_rating"] == pytest.approx(expected_career_r)
        assert rc["replay_impact"]["impact_rating"] == pytest.approx(expected_career_r)
    finally:
        dbm.close()


