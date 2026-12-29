"""WG stat normalization, diff computation, and view-model builders."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from wows_bot.db.repository import BattleRecordInput, ShipMeta
from wows_bot.services.match_modes import is_ranked
from wows_bot.services.pr import (
    ExpectedShipValues,
    ShipNormalizedPRResult,
    calculate_pr_aggregate,
    calculate_pr_ship_normalized,
    calculate_pr_single_ship,
    classify_pr,
    win_rate_color,
)
from wows_bot.services.rating import (
    classify_rating,
    rate_actual_match_v2,
    resolve_expected_values,
)

TRACKED_MODES: tuple[str, ...] = ("pvp_solo", "pvp_div2", "pvp_div3", "rank_solo")


def extract_mode_bucket(ship_entry: dict[str, Any], mode: str) -> dict[str, int]:
    b = ship_entry.get(mode) or {}
    main_bat = b.get("main_battery") or {}
    return {
        "battles": int(b.get("battles") or 0),
        "wins": int(b.get("wins") or 0),
        "survived_battles": int(b.get("survived_battles") or 0),
        "damage_dealt": int(b.get("damage_dealt") or 0),
        "frags": int(b.get("frags") or 0),
        "xp": int(b.get("xp") or 0),
        "damage_scouting": int(b.get("damage_scouting") or 0),
        "art_agro": int(b.get("art_agro") or 0),
        "torpedo_agro": int(b.get("torpedo_agro") or 0),
        "planes_killed": int(b.get("planes_killed") or 0),
        "main_hits": int(main_bat.get("hits") or 0),
        "main_shots": int(main_bat.get("shots") or 0),
        "max_damage_dealt": int(b.get("max_damage_dealt") or 0),
        "max_frags_battle": int(b.get("max_frags_battle") or 0),
        **{
            field: int(b[field] or 0)
            for field in ("capture_points", "dropped_capture_points")
            if b.get(field) is not None
        },
    }


def compact_ship_snapshot(ship_entry: dict[str, Any]) -> dict[str, Any]:
    """Store a compact, deterministic representation of a ship's cumulative stats."""
    out: dict[str, Any] = {}
    for mode in ("pvp", *TRACKED_MODES):
        bucket = extract_mode_bucket(ship_entry, mode)
        if bucket["battles"] > 0:
            out[mode] = bucket
    return out


def compute_ship_deltas(
    *,
    realm: str,
    account_id: int,
    nickname: str,
    clan_tag: str | None,
    battle_time: int,
    old_snapshots: dict[int, dict[str, Any]],
    new_snapshots: dict[int, dict[str, Any]],
    ships_meta: dict[int, ShipMeta],
    expected_map: dict[int, ExpectedShipValues],
) -> list[BattleRecordInput]:
    """Compare old vs new ship snapshots and emit a BattleRecordInput for every mode delta."""
    records: list[BattleRecordInput] = []
    for ship_id, new_ship in new_snapshots.items():
        old_ship = old_snapshots.get(ship_id) or {}
        meta = ships_meta.get(ship_id)
        tier = meta.tier if meta else 0
        expected = expected_map.get(ship_id)

        for mode in TRACKED_MODES:
            new_b = new_ship.get(mode) or {}
            old_b = old_ship.get(mode) or {}
            b_delta = int(new_b.get("battles") or 0) - int(old_b.get("battles") or 0)
            if b_delta <= 0:
                continue

            wins_d = max(0, int(new_b.get("wins") or 0) - int(old_b.get("wins") or 0))
            surv_d = max(0, int(new_b.get("survived_battles") or 0) - int(old_b.get("survived_battles") or 0))
            dmg_d = max(0, int(new_b.get("damage_dealt") or 0) - int(old_b.get("damage_dealt") or 0))
            frags_d = max(0, int(new_b.get("frags") or 0) - int(old_b.get("frags") or 0))
            xp_d = max(0, int(new_b.get("xp") or 0) - int(old_b.get("xp") or 0))
            spot_d = max(0, int(new_b.get("damage_scouting") or 0) - int(old_b.get("damage_scouting") or 0))
            pot_d = max(
                0,
                (int(new_b.get("art_agro") or 0) + int(new_b.get("torpedo_agro") or 0))
                - (int(old_b.get("art_agro") or 0) + int(old_b.get("torpedo_agro") or 0)),
            )
            planes_d = max(0, int(new_b.get("planes_killed") or 0) - int(old_b.get("planes_killed") or 0))
            hits_d = max(0, int(new_b.get("main_hits") or 0) - int(old_b.get("main_hits") or 0))
            shots_d = max(0, int(new_b.get("main_shots") or 0) - int(old_b.get("main_shots") or 0))

            pr_val = calculate_pr_single_ship(b_delta, dmg_d, frags_d, wins_d, expected)

            records.append(
                BattleRecordInput(
                    realm=realm,  # type: ignore[arg-type]
                    account_id=account_id,
                    nickname=nickname,
                    clan_tag=clan_tag,
                    ship_id=ship_id,
                    ship_tier=tier,
                    battle_type=mode,
                    battle_time=battle_time,
                    battles_delta=b_delta,
                    wins_delta=wins_d,
                    survived_delta=surv_d,
                    damage_delta=dmg_d,
                    frags_delta=frags_d,
                    xp_delta=xp_d,
                    spotting_delta=spot_d,
                    potential_delta=pot_d,
                    planes_delta=planes_d,
                    main_hits_delta=hits_d,
                    main_shots_delta=shots_d,
                    pr_value=pr_val,
                )
            )
    return records


def summarize_mode_across_ships(
    ships_stats: list[dict[str, Any]],
    mode: str,
    expected_map: dict[int, ExpectedShipValues],
) -> dict[str, Any]:
    battles = wins = survived = damage = frags = xp = spotting = potential = planes = hits = shots = 0
    pr_rows: list[tuple[int, int, float, float, float]] = []

    for entry in ships_stats:
        sid = int(entry.get("ship_id") or 0)
        b = extract_mode_bucket(entry, mode)
        if b["battles"] <= 0:
            continue
        battles += b["battles"]
        wins += b["wins"]
        survived += b["survived_battles"]
        damage += b["damage_dealt"]
        frags += b["frags"]
        xp += b["xp"]
        spotting += b["damage_scouting"]
        potential += b["art_agro"] + b["torpedo_agro"]
        planes += b["planes_killed"]
        hits += b["main_hits"]
        shots += b["main_shots"]
        pr_rows.append((sid, b["battles"], b["damage_dealt"], b["frags"], b["wins"]))

    pr_val = calculate_pr_aggregate(pr_rows, expected_map) if battles > 0 else 0.0
    pr_info = classify_pr(pr_val)
    deaths = max(1, battles - survived)
    wr = (wins / battles * 100.0) if battles > 0 else 0.0
    return {
        "mode": mode,
        "battles": battles,
        "wins": wins,
        "win_rate": round(wr, 2),
        "win_rate_color": win_rate_color(wr),
        "survival_rate": round(survived / battles * 100.0, 1) if battles > 0 else 0.0,
        "avg_damage": int(round(damage / battles)) if battles > 0 else 0,
        "avg_frags": round(frags / battles, 2) if battles > 0 else 0.0,
        "kd": round(frags / deaths, 2) if battles > 0 else 0.0,
        "avg_xp": int(round(xp / battles)) if battles > 0 else 0,
        "avg_spotting": int(round(spotting / battles)) if battles > 0 else 0,
        "avg_potential": int(round(potential / battles)) if battles > 0 else 0,
        "avg_planes": round(planes / battles, 2) if battles > 0 else 0.0,
        "hit_ratio": round(hits / shots * 100.0, 1) if shots > 0 else 0.0,
        "pr": pr_info.value,
        "pr_tier_key": pr_info.tier_key,
        "pr_color": pr_info.color,
        "pr_next": pr_info.next_value,
    }


def summarize_ship_normalized_pr(
    rows: list[tuple[int, int, float, float, float]],
    expected_map: dict[int, ExpectedShipValues],
    ships_meta: dict[int, ShipMeta],
) -> ShipNormalizedPRResult:
    def fallback(ship_id: int) -> ExpectedShipValues | None:
        meta = ships_meta.get(ship_id)
        if meta is None:
            return None
        expected, _ = resolve_expected_values(
            ship_id, tier=meta.tier, ship_type=meta.ship_type,
            expected_map=expected_map, ships_meta=ships_meta,
        )
        return expected

    return calculate_pr_ship_normalized(
        rows, expected_map,
        ship_classes={sid: ships_meta[sid].ship_type for sid, *_ in rows if sid in ships_meta},
        fallback_resolver=fallback,
    )


def _pr_provenance(
    result: ShipNormalizedPRResult, baseline_meta: dict[str, Any] | None
) -> dict[str, Any]:
    meta = baseline_meta or {}
    return {
        "source": meta.get("source"),
        "fetched_at": meta.get("fetched_at"),
        "is_fallback": bool(meta.get("is_fallback")),
        "total_ships": result.total_ships,
        "exact_ships": result.exact_ships,
        "fallback_ships": result.fallback_ships,
        "unrated_ships": result.unrated_ships,
        "covered_battles": result.covered_battles,
        "total_battles": result.total_battles,
    }


def _ship_norm_fields(result: ShipNormalizedPRResult) -> dict[str, Any]:
    normalized = classify_pr(result.ship_norm_pr)
    return {
        "ship_norm_pr": normalized.value,
        "ship_norm_pr_color": normalized.color,
        "ship_norm_pr_tier_key": normalized.tier_key,
    }


def _weighted_rating_value(pairs: list[tuple[float | None, int]]) -> float | None:
    weighted_sum = 0.0
    total_battles = 0
    for rating, battles in pairs:
        if rating is None or battles <= 0:
            continue
        weighted_sum += float(rating) * int(battles)
        total_battles += int(battles)
    if total_battles <= 0:
        return None
    return round(weighted_sum / total_battles, 2)


def _apply_weighted_impact_rating(
    target: dict[str, Any], pairs: list[tuple[float | None, int]]
) -> float | None:
    """Set battle-weighted Rating v2 (`impact_rating`, color, tier_key) on `target`."""
    weighted_rating = _weighted_rating_value(pairs)
    if weighted_rating is None:
        target["impact_rating"] = None
        target["impact_rating_color"] = "#64748b"
        target["impact_rating_tier_key"] = "hidden"
        return None
    tier_key, color = classify_rating(weighted_rating)
    target["impact_rating"] = weighted_rating
    target["impact_rating_color"] = color
    target["impact_rating_tier_key"] = tier_key
    return weighted_rating


def deduplicate_match_scores(
    match_scores: list[dict[str, Any]] | None,
    *,
    mode: str | None = None,
    exclude_afk: bool = True,
) -> list[dict[str, Any]]:
    """Deduplicate paired replay/API battle scores while preserving distinct battles and battle-level AFK status.

    - Distinct positive `arena_unique_id` rows are NEVER collapsed even if their `roster_key` matches
      (rematches with the same lobby share a roster hash).
    - A `replay_verified` row (even when `is_afk=True`) suppresses its paired `api_exact` (`arena_unique_id == 0`)
      row on the same `(ship_id, mode)` when either `roster_key` matches within ±180s or timestamps are
      within ±90s (so rematches 10–20 minutes later with the same roster are never collapsed).
    - Battle-level AFK filtering runs AFTER pairing so an AFK replay suppresses its paired API row.
    """
    pair_window_s = 180
    eligible: list[dict[str, Any]] = []
    for row in match_scores or ():
        row_mode = str(row.get("mode") or "")
        if mode is not None and row_mode != mode:
            continue
        if row.get("actual_rating_v2") is None or row.get("actual_impact_pr") is None:
            continue
        if str(row.get("signal_tier") or "") not in ("replay_verified", "api_exact"):
            continue
        eligible.append(row)

    # Separate replay rows (positive arena_unique_id or replay_verified) from arena-0 API rows.
    # Include AFK replays during pairing so they suppress their paired radar API rows.
    replays_by_bucket: dict[tuple[int, str], list[dict[str, Any]]] = {}
    seen_arenas: set[tuple[int, str, int]] = set()
    kept_replays: list[dict[str, Any]] = []
    api_rows: list[dict[str, Any]] = []

    ordered = sorted(
        eligible,
        key=lambda r: (
            0 if str(r.get("signal_tier") or "") == "replay_verified" else 1,
            -int(r.get("played_at") or 0),
            -int(r.get("arena_unique_id") or 0),
        ),
    )
    for row in ordered:
        sid = int(row.get("ship_id") or 0)
        row_mode = str(row.get("mode") or "")
        arena_id = int(row.get("arena_unique_id") or 0)
        tier = str(row.get("signal_tier") or "")
        if tier == "replay_verified" or arena_id > 0:
            if arena_id > 0:
                akey = (sid, row_mode, arena_id)
                if akey in seen_arenas:
                    continue
                seen_arenas.add(akey)
            replays_by_bucket.setdefault((sid, row_mode), []).append(row)
            kept_replays.append(row)
        else:
            api_rows.append(row)

    kept_api: list[dict[str, Any]] = []
    seen_api_by_bucket: dict[tuple[int, str], list[dict[str, Any]]] = {}
    for row in api_rows:
        sid = int(row.get("ship_id") or 0)
        row_mode = str(row.get("mode") or "")
        rk = str(row.get("roster_key") or "")
        played_at = int(row.get("played_at") or 0)
        bucket_replays = replays_by_bucket.get((sid, row_mode), [])
        paired_with_replay = False
        for rep in bucket_replays:
            rep_rk = str(rep.get("roster_key") or "")
            rep_ts = int(rep.get("played_at") or 0)
            same_roster = bool(rk and rk == rep_rk)
            if same_roster and (
                played_at <= 0 or rep_ts <= 0 or abs(played_at - rep_ts) <= pair_window_s
            ):
                paired_with_replay = True
                break
            if played_at > 0 and rep_ts > 0 and abs(played_at - rep_ts) <= 90:
                paired_with_replay = True
                break
        if paired_with_replay:
            continue

        # Also collapse duplicate arena-0 API rows for the same roster within the tight start window.
        prior_apis = seen_api_by_bucket.setdefault((sid, row_mode), [])
        dup_api = any(
            rk
            and rk == str(prev.get("roster_key") or "")
            and (
                played_at <= 0
                or int(prev.get("played_at") or 0) <= 0
                or abs(played_at - int(prev.get("played_at") or 0)) <= pair_window_s
            )
            for prev in prior_apis
        )
        if dup_api:
            continue
        prior_apis.append(row)
        kept_api.append(row)

    merged = [*kept_replays, *kept_api]
    if exclude_afk:
        merged = [r for r in merged if not r.get("is_afk")]
    merged.sort(
        key=lambda r: (int(r.get("played_at") or 0), int(r.get("arena_unique_id") or 0)),
        reverse=True,
    )
    return merged


def _group_match_scores(
    match_scores: list[dict[str, Any]] | None, *, mode: str = "pvp"
) -> dict[int, list[dict[str, Any]]]:
    """Group deduplicated single-battle Post-Game scores (newest-first) by ship_id."""
    grouped: dict[int, list[dict[str, Any]]] = {}
    for row in deduplicate_match_scores(match_scores, mode=mode, exclude_afk=True):
        row_sid = int(row.get("ship_id") or 0)
        if row_sid > 0:
            grouped.setdefault(row_sid, []).append(row)
    return grouped


def _select_ship_match_scores(
    scores_by_ship: dict[int, list[dict[str, Any]]] | None,
    ship_id: int,
    battles: int,
    *,
    v2_classic_pr: int | None,
) -> list[dict[str, Any]]:
    if not scores_by_ship or battles <= 0:
        return []
    candidates = scores_by_ship.get(ship_id, [])
    if not candidates:
        return []
    if battles == 1:
        for cand in candidates:
            cand_classic = cand.get("actual_classic_pr")
            if v2_classic_pr is not None and v2_classic_pr > 0:
                if cand_classic is None:
                    continue
                if not _classic_pr_agrees({"classic_pr": v2_classic_pr}, cand):
                    continue
            return [cand]
        return []
    return candidates[:battles]


def _rate_ship_bucket(
    *,
    ship_id: int,
    battles: int,
    wins: int,
    damage: int,
    frags: int,
    spotting: int,
    potential: int,
    planes: int,
    survived: int,
    expected_map: dict[int, ExpectedShipValues],
    ships_meta: dict[int, ShipMeta],
    population_baselines: dict[int, dict[str, float]] | None = None,
    capture_points: float | None = None,
    dropped_capture_points: float | None = None,
    scores_by_ship: dict[int, list[dict[str, Any]]] | None = None,
    mode: str = "pvp",
) -> dict[str, Any]:
    """Rate one ship/mode bucket with Rating v2 and overlay matching Post-Game scores when available."""
    record_in: dict[str, Any] = {
        "ship_id": ship_id,
        "battle_type": mode,
        "battles_delta": battles,
        "wins_delta": wins,
        "damage_delta": damage,
        "frags_delta": frags,
        "spotting_delta": spotting,
        "potential_delta": potential,
        "planes_delta": planes,
        "survived_delta": survived,
    }
    if capture_points is not None:
        record_in["capture_points"] = capture_points
    if dropped_capture_points is not None:
        record_in["dropped_capture_points"] = dropped_capture_points

    rated = enrich_battle_record_rating(
        record_in,
        expected_map=expected_map,
        ships_meta=ships_meta,
        population_baselines=population_baselines,
    )
    api_impact_pr = int(rated["impact_pr"]) if rated.get("impact_pr") is not None else None
    api_rating = float(rated["impact_rating"]) if rated.get("impact_rating") is not None else None
    v2_classic_pr = int(rated["classic_pr"]) if rated.get("classic_pr") is not None else None

    matched_scores = _select_ship_match_scores(
        scores_by_ship, ship_id, battles, v2_classic_pr=v2_classic_pr
    )
    impact_pr = api_impact_pr
    impact_rating = api_rating
    signal_tier = rated.get("signal_tier")
    n_matched = len(matched_scores)
    if matched_scores:
        rec_rating = sum(float(r["actual_rating_v2"]) for r in matched_scores) / n_matched
        rec_ipr = sum(float(r["actual_impact_pr"]) for r in matched_scores) / n_matched
        w = min(1.0, n_matched / battles)
        impact_rating = round(
            w * rec_rating + (1.0 - w) * impact_rating if impact_rating is not None else rec_rating,
            2,
        )
        impact_pr = int(
            round(w * rec_ipr + (1.0 - w) * impact_pr if impact_pr is not None else rec_ipr)
        )
        if n_matched >= battles:
            signal_tier = (
                "replay_verified"
                if all(str(r.get("signal_tier") or "") == "replay_verified" for r in matched_scores)
                else "api_exact"
            )
        else:
            signal_tier = "api_diluted"

    impact_pr_info = classify_pr(impact_pr) if impact_pr is not None else None
    rating_tier_key, rating_color = classify_rating(impact_rating)
    return {
        "impact_pr": impact_pr_info.value if impact_pr_info is not None else None,
        "impact_pr_color": impact_pr_info.color if impact_pr_info is not None else "#64748b",
        "impact_pr_tier_key": impact_pr_info.tier_key if impact_pr_info is not None else "bad",
        "impact_rating": impact_rating,
        "impact_rating_color": rating_color,
        "impact_rating_tier_key": rating_tier_key,
        "api_impact_rating": api_rating,
        "signal_tier": signal_tier,
        "expected_source": rated.get("expected_source"),
        "matched_battles": n_matched,
    }


def _bucket_utility_averages(bucket: dict[str, int]) -> dict[str, float]:
    battles = bucket["battles"]
    if battles <= 0:
        return {}
    return {
        field: bucket[field] / battles
        for field in ("capture_points", "dropped_capture_points")
        if field in bucket
    }


def apply_match_score_to_battle_record(record: dict[str, Any], score: dict[str, Any]) -> None:
    """Overlay an authoritative Post-Game score (replay or radar) onto a battle record."""
    impact_pr = score.get("actual_impact_pr")
    rating_v2 = score.get("actual_rating_v2")
    if impact_pr is None or rating_v2 is None:
        return
    signal_tier = str(score.get("signal_tier") or "api_exact")
    updates: dict[str, Any] = {
        "signal_tier": signal_tier,
        "impact_pr": int(impact_pr),
        "impact_pr_color": classify_pr(float(impact_pr)).color,
        "impact_rating": float(rating_v2),
        "impact_rating_color": classify_rating(float(rating_v2))[1],
    }
    base_xp = score.get("actual_base_xp")
    is_replay_row = signal_tier == "replay_verified" or int(score.get("arena_unique_id") or 0) > 0
    if base_xp is not None and is_replay_row:
        updates["base_xp"] = int(base_xp)
    record.update(updates)


MATCH_SCORE_TIGHT_WINDOW_SECONDS = 300
MATCH_SCORE_PAST_WINDOW_SECONDS = 1800
MATCH_SCORE_FUTURE_WINDOW_SECONDS = 300


def score_row_key(row: dict[str, Any]) -> tuple[str, int]:
    """Stable identifier for 1-to-1 consumption of a `radar_player_match_scores` row."""
    return (str(row.get("roster_key") or ""), int(row.get("arena_unique_id") or 0))


def _classic_pr_agrees(record: dict[str, Any], row: dict[str, Any]) -> bool:
    rec_classic = record.get("classic_pr")
    row_classic = row.get("actual_classic_pr")
    if rec_classic is None or row_classic is None:
        return True
    rec_val = float(rec_classic)
    row_val = float(row_classic)
    tol = max(40.0, abs(rec_val) * 0.04)
    return abs(rec_val - row_val) <= tol


def select_matching_battle_score(
    record: dict[str, Any],
    scores: list[dict[str, Any]],
    *,
    anchor_time: int | None = None,
    tight_window: int = MATCH_SCORE_TIGHT_WINDOW_SECONDS,
    max_past_window: int = MATCH_SCORE_PAST_WINDOW_SECONDS,
    max_future_window: int = MATCH_SCORE_FUTURE_WINDOW_SECONDS,
    min_played_at: int | None = None,
    max_played_at: int | None = None,
    excluded_score_keys: set[tuple[str, int]] | None = None,
) -> dict[str, Any] | None:
    """Find the unambiguous authoritative Post-Game score for a single-battle record.

    Prefers replay-backed rows (`signal_tier == 'replay_verified'` or `arena_unique_id > 0`)
    over WG API radar rows, checking a tight ±5 min window before falling back to a wider
    corroborated match-duration window so battle-start vs WG `last_battle_time` offsets
    still match without contaminating consecutive same-ship battles.
    """
    if int(record.get("battles_delta") or 0) != 1:
        return None
    ref_time = int(anchor_time if anchor_time is not None else (record.get("battle_time") or 0))
    if ref_time <= 0:
        return None
    battle_type = str(record.get("battle_type") or "pvp")
    mode = "pvp" if battle_type.startswith("pvp") else battle_type
    ship_id = int(record.get("ship_id") or 0)

    def _pick_from(candidates: list[dict[str, Any]]) -> tuple[dict[str, Any] | None, bool]:
        replay_rows = [
            row
            for row in candidates
            if row.get("signal_tier") == "replay_verified" or int(row.get("arena_unique_id") or 0) > 0
        ]
        api_rows = [
            row
            for row in candidates
            if row.get("signal_tier") == "api_exact" and int(row.get("arena_unique_id") or 0) == 0
        ]
        if replay_rows and api_rows:
            # Never let a distant replay (>90s) preempt an exact-time radar API row (<=60s)
            # from a different short consecutive battle.
            closest_replay_dt = min(abs(int(r["played_at"]) - ref_time) for r in replay_rows)
            close_api = [r for r in api_rows if abs(int(r["played_at"]) - ref_time) <= 60]
            if closest_replay_dt > 90 and len(close_api) == 1:
                return close_api[0], True
        if replay_rows:
            return (replay_rows[0], True) if len(replay_rows) == 1 else (None, True)
        if len(api_rows) == 1:
            return api_rows[0], True
        return None, bool(api_rows)

    eligible: list[dict[str, Any]] = []
    for row in scores:
        if int(row.get("ship_id") or 0) != ship_id or str(row.get("mode") or "") != mode:
            continue
        if row.get("actual_impact_pr") is None or row.get("actual_rating_v2") is None:
            continue
        if excluded_score_keys is not None and score_row_key(row) in excluded_score_keys:
            continue
        played_at = int(row["played_at"])
        if min_played_at is not None and played_at < min_played_at:
            continue
        if max_played_at is not None and played_at > max_played_at:
            continue
        if not _classic_pr_agrees(record, row):
            continue
        eligible.append(row)
    if not eligible:
        return None

    tight = [row for row in eligible if abs(int(row["played_at"]) - ref_time) <= tight_window]
    if tight:
        picked, decided = _pick_from(tight)
        if decided:
            return picked

    # Wide-window fallback (battle-start vs battle-end offset) requires numeric classic_pr
    # corroboration so an unmatched consecutive same-ship game cannot steal an earlier score.
    wide = [
        row
        for row in eligible
        if (ref_time - max_past_window) <= int(row["played_at"]) <= (ref_time + max_future_window)
        and record.get("classic_pr") is not None
        and row.get("actual_classic_pr") is not None
    ]
    if wide:
        picked, _ = _pick_from(wide)
        return picked
    return None


def enrich_battle_records_with_scores(
    records: list[dict[str, Any]],
    *,
    repo: Any,
    accounts_repo: Any | None,
    expected_map: dict[int, ExpectedShipValues],
    ships_meta: dict[int, ShipMeta],
    population_baselines: dict[int, dict[str, float]] | None = None,
    fallback_anchor_time: int | None = None,
) -> None:
    """Enrich battle records with Rating v2 and attach authoritative Post-Game scores identically
    for Battle Feed and Discord auto-post.

    Enforces:
    - Identical privacy checks (hidden profiles never read/expose match scores),
    - Identical `[since_ts, until_ts]` lookup window around the batch's battle times,
    - `classic_pr` computation BEFORE score selection so wide-window corroboration works,
    - Previous-battle boundary clamping + 1-to-1 score consumption across consecutive games.
    """
    for record in records:
        enrich_battle_record_rating(
            record,
            expected_map=expected_map,
            ships_meta=ships_meta,
            population_baselines=population_baselines,
        )

    if accounts_repo is None:
        return

    single_records: list[tuple[int, dict[str, Any], int]] = []
    windows_by_account: dict[tuple[str, int], tuple[int, int]] = {}
    for idx, record in enumerate(records):
        if int(record.get("battles_delta") or 0) != 1:
            continue
        realm = record.get("realm")
        account_id = record.get("account_id")
        if not realm or not account_id:
            continue
        anchor_ts = int(
            record.get("battle_time")
            or record.get("detected_at")
            or fallback_anchor_time
            or 0
        )
        if anchor_ts <= 0:
            continue
        key = (str(realm), int(account_id))
        lo = anchor_ts - MATCH_SCORE_PAST_WINDOW_SECONDS
        hi = anchor_ts + MATCH_SCORE_FUTURE_WINDOW_SECONDS
        prev = windows_by_account.get(key)
        windows_by_account[key] = (lo, hi) if prev is None else (min(prev[0], lo), max(prev[1], hi))
        single_records.append((idx, record, anchor_ts))

    if not single_records:
        return

    scores_by_account: dict[tuple[str, int], list[dict[str, Any]]] = {}
    for (realm, account_id), (since_ts, until_ts) in windows_by_account.items():
        tracked_getter = getattr(repo, "get_tracked_account", None)
        tracked = tracked_getter(realm, account_id) if callable(tracked_getter) else None
        if tracked and tracked.hidden_profile:
            purge = getattr(accounts_repo, "delete_player_match_scores", None)
            if callable(purge):
                purge(realm, account_id)
            scores_by_account[(realm, account_id)] = []
            continue
        scores_by_account[(realm, account_id)] = accounts_repo.get_player_match_scores(
            realm,
            account_id,
            since_ts=since_ts,
            until_ts=until_ts,
            limit=200,
        )

    # Group single-battle records by (realm, account_id, ship_id, mode) to clamp against
    # neighboring same-ship battles in the batch (and the immediately preceding DB battle).
    grouped_times: dict[tuple[str, int, int, str], list[int]] = {}
    for _, record, anchor_ts in single_records:
        bt = str(record.get("battle_type") or "pvp")
        mode = "pvp" if bt.startswith("pvp") else bt
        gkey = (str(record["realm"]), int(record["account_id"]), int(record["ship_id"]), mode)
        grouped_times.setdefault(gkey, []).append(anchor_ts)
    for times in grouped_times.values():
        times.sort()

    prev_bt_getter = getattr(repo, "get_previous_ship_battle_time", None)

    def _bounds_for(record: dict[str, Any], anchor_ts: int) -> tuple[int | None, int | None]:
        realm = str(record["realm"])
        aid = int(record["account_id"])
        sid = int(record["ship_id"])
        bt = str(record.get("battle_type") or "pvp")
        mode = "pvp" if bt.startswith("pvp") else bt
        times = grouped_times.get((realm, aid, sid, mode), [])
        prev_bt: int | None = None
        next_bt: int | None = None
        for t in times:
            if t < anchor_ts:
                prev_bt = t
            elif t > anchor_ts and next_bt is None:
                next_bt = t
        if prev_bt is None and callable(prev_bt_getter):
            prev_bt = prev_bt_getter(realm, aid, sid, before_battle_time=anchor_ts)
        min_ts = (prev_bt + 1) if (prev_bt is not None and anchor_ts - prev_bt > 60) else None
        max_ts = (next_bt - 1) if (next_bt is not None and next_bt - anchor_ts > 60) else None
        return min_ts, max_ts

    # Two-pass 1-to-1 assignment per (realm, account_id): pick closest matches first so an
    # unmatched consecutive battle can never steal an adjacent battle's score row.
    by_account_records: dict[tuple[str, int], list[tuple[dict[str, Any], int]]] = {}
    for _, record, anchor_ts in single_records:
        by_account_records.setdefault((str(record["realm"]), int(record["account_id"])), []).append(
            (record, anchor_ts)
        )

    for acct_key, acct_recs in by_account_records.items():
        scores = scores_by_account.get(acct_key, [])
        if not scores:
            continue
        used_keys: set[tuple[str, int]] = set()
        # Process records that have a closer candidate score first.
        pending = list(acct_recs)
        while pending:
            best_idx: int | None = None
            best_score: dict[str, Any] | None = None
            best_dist: int | None = None
            for i, (rec, anchor_ts) in enumerate(pending):
                min_ts, max_ts = _bounds_for(rec, anchor_ts)
                cand = select_matching_battle_score(
                    rec,
                    scores,
                    anchor_time=anchor_ts,
                    min_played_at=min_ts,
                    max_played_at=max_ts,
                    excluded_score_keys=used_keys,
                )
                if cand is None:
                    continue
                dist = abs(int(cand["played_at"]) - anchor_ts)
                if best_dist is None or dist < best_dist:
                    best_dist = dist
                    best_idx = i
                    best_score = cand
            if best_idx is None or best_score is None:
                break
            matched_rec, _ = pending.pop(best_idx)
            used_keys.add(score_row_key(best_score))
            apply_match_score_to_battle_record(matched_rec, best_score)


def enrich_battle_record_rating(
    record: dict[str, Any],
    *,
    expected_map: dict[int, ExpectedShipValues],
    ships_meta: dict[int, ShipMeta],
    population_baselines: dict[int, dict[str, float]] | None = None,
    replay_score: dict[str, Any] | None = None,
) -> dict[str, Any]:
    sid = int(record["ship_id"])
    meta = ships_meta.get(sid)
    battles = int(record["battles_delta"])
    survived = record.get("survived_delta")
    rated = rate_actual_match_v2(
        ship_id=sid,
        tier=meta.tier if meta else int(record.get("ship_tier") or 0),
        ship_type=meta.ship_type if meta else "",
        battles_delta=battles,
        wins_delta=int(record["wins_delta"]),
        damage_delta=int(record["damage_delta"]),
        frags_delta=int(record["frags_delta"]),
        spotting_delta=int(record.get("spotting_delta") or 0),
        potential_delta=int(record.get("potential_delta") or 0),
        planes_delta=int(record.get("planes_delta") or 0),
        attribution_status="exact" if battles == 1 else "diluted",
        predicted_rating=None,
        expected_map=expected_map,
        ships_meta=ships_meta,
        population_baselines=population_baselines,
        post_source="wg_api",
        survived=bool(survived) if battles == 1 and survived is not None else None,
        capture_points=record.get("capture_points"),
        dropped_capture_points=record.get("dropped_capture_points"),
        ranked=is_ranked(record.get("battle_type")),
    )
    impact_pr = rated["actual_impact_pr"]
    record.update(
        classic_pr=rated["actual_classic_pr"],
        impact_pr=impact_pr,
        impact_pr_color=classify_pr(impact_pr).color if impact_pr is not None else None,
        impact_rating=rated["actual_rating"],
        impact_rating_color=rated["color"],
        signal_tier=rated["signal_tier"],
        expected_source=rated["expected_source"],
        potential_delta=int(record.get("potential_delta") or 0),
    )
    if replay_score is not None and battles == 1:
        apply_match_score_to_battle_record(record, replay_score)
    return record


def build_ship_stats(
    *,
    entry: dict[str, Any],
    ship: ShipMeta,
    expected_map: dict[int, ExpectedShipValues],
    ships_meta: dict[int, ShipMeta],
    baseline_meta: dict[str, Any] | None = None,
    population_baselines: dict[int, dict[str, float]] | None = None,
    match_scores: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    pvp = summarize_mode_across_ships([entry], "pvp", expected_map)
    bucket = extract_mode_bucket(entry, "pvp")
    battles = bucket["battles"]
    result = summarize_ship_normalized_pr(
        [(ship.ship_id, battles, bucket["damage_dealt"], bucket["frags"], bucket["wins"])],
        expected_map, ships_meta,
    )
    pvp_scores = _group_match_scores(match_scores, mode="pvp")
    rank_scores = _group_match_scores(match_scores, mode="rank_solo")
    pvp_rated = _rate_ship_bucket(
        ship_id=ship.ship_id,
        battles=battles,
        wins=bucket["wins"],
        damage=bucket["damage_dealt"],
        frags=bucket["frags"],
        spotting=bucket["damage_scouting"],
        potential=bucket["art_agro"] + bucket["torpedo_agro"],
        planes=bucket["planes_killed"],
        survived=bucket["survived_battles"],
        expected_map=expected_map,
        ships_meta=ships_meta,
        population_baselines=population_baselines,
        scores_by_ship=pvp_scores,
        **_bucket_utility_averages(bucket),
    )
    pvp.update(
        pr_int=pvp["pr"],
        ship_norm_pr=round(result.ship_norm_pr),
        impact_pr=pvp_rated["impact_pr"],
        impact_pr_color=pvp_rated["impact_pr_color"],
        impact_pr_tier_key=(
            pvp_rated["impact_pr_tier_key"]
            if pvp_rated["impact_pr"] is not None
            else pvp["pr_tier_key"]
        ),
        impact_rating=pvp_rated["impact_rating"],
        impact_rating_color=pvp_rated["impact_rating_color"],
        api_impact_rating=pvp_rated["api_impact_rating"],
        signal_tier=pvp_rated["signal_tier"],
        expected_source=pvp_rated["expected_source"],
        matched_battles=pvp_rated["matched_battles"],
    )
    modes: dict[str, dict[str, Any]] = {}
    for mode in TRACKED_MODES:
        m_summary = summarize_mode_across_ships([entry], mode, expected_map)
        m_bucket = extract_mode_bucket(entry, mode)
        m_battles = m_bucket["battles"]
        if m_battles > 0:
            if mode.startswith("pvp") and m_battles == battles:
                m_rated = pvp_rated
            else:
                mode_scores = rank_scores if mode == "rank_solo" else None
                m_rated = _rate_ship_bucket(
                    ship_id=ship.ship_id,
                    battles=m_battles,
                    wins=m_bucket["wins"],
                    damage=m_bucket["damage_dealt"],
                    frags=m_bucket["frags"],
                    spotting=m_bucket["damage_scouting"],
                    potential=m_bucket["art_agro"] + m_bucket["torpedo_agro"],
                    planes=m_bucket["planes_killed"],
                    survived=m_bucket["survived_battles"],
                    expected_map=expected_map,
                    ships_meta=ships_meta,
                    population_baselines=population_baselines,
                    scores_by_ship=mode_scores,
                    mode=mode,
                    **_bucket_utility_averages(m_bucket),
                )
            m_summary.update(
                impact_pr=m_rated["impact_pr"],
                impact_pr_color=m_rated["impact_pr_color"],
                impact_rating=m_rated["impact_rating"],
                impact_rating_color=m_rated["impact_rating_color"],
                signal_tier=m_rated["signal_tier"],
                expected_source=m_rated["expected_source"],
                matched_battles=m_rated["matched_battles"],
            )
        modes[mode] = m_summary
    return {
        "pvp": pvp,
        "modes": modes,
        "max_damage": bucket["max_damage_dealt"],
        "max_frags": bucket["max_frags_battle"],
        "expected_source": pvp_rated["expected_source"],
        "pr_provenance": _pr_provenance(result, baseline_meta),
    }


def build_player_overview(
    *,
    realm: str,
    account_info: dict[str, Any],
    ships_stats: list[dict[str, Any]],
    clan_info: dict[str, Any] | None,
    ships_meta: dict[int, ShipMeta],
    expected_map: dict[int, ExpectedShipValues],
    lang: str = "zh",
    baseline_meta: dict[str, Any] | None = None,
    population_baselines: dict[int, dict[str, float]] | None = None,
    match_scores: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    pvp = summarize_mode_across_ships(ships_stats, "pvp", expected_map)
    modes = {
        m: summarize_mode_across_ships(ships_stats, m, expected_map)
        for m in TRACKED_MODES
    }
    pvp_scores = _group_match_scores(match_scores, mode="pvp")
    rank_scores = _group_match_scores(match_scores, mode="rank_solo")

    # Ship class & tier breakdown for PVP + mode-level Rating v2 & ship-normalized PR
    by_type: dict[str, dict[str, Any]] = {}
    by_tier: dict[int, int] = {t: 0 for t in range(1, 12)}
    top_ships: list[dict[str, Any]] = []
    pvp_rating_pairs: list[tuple[float | None, int]] = []
    pvp_api_rating_pairs: list[tuple[float | None, int]] = []
    mode_pr_rows: dict[str, list[tuple[int, int, float, float, float]]] = {m: [] for m in TRACKED_MODES}
    mode_rating_pairs: dict[str, list[tuple[float | None, int]]] = {m: [] for m in TRACKED_MODES}

    for entry in ships_stats:
        sid = int(entry.get("ship_id") or 0)
        meta = ships_meta.get(sid)
        stype = meta.ship_type if meta else "Unknown"
        tier = meta.tier if meta else 0

        b = extract_mode_bucket(entry, "pvp")
        pvp_battles = b["battles"]
        pvp_rated: dict[str, Any] | None = None
        if pvp_battles > 0:
            if 1 <= tier <= 11:
                by_tier[tier] += pvp_battles

            pvp_rated = _rate_ship_bucket(
                ship_id=sid,
                battles=pvp_battles,
                wins=b["wins"],
                damage=b["damage_dealt"],
                frags=b["frags"],
                spotting=b["damage_scouting"],
                potential=b["art_agro"] + b["torpedo_agro"],
                planes=b["planes_killed"],
                survived=b["survived_battles"],
                expected_map=expected_map,
                ships_meta=ships_meta,
                population_baselines=population_baselines,
                scores_by_ship=pvp_scores,
                **_bucket_utility_averages(b),
            )
            pvp_rating_pairs.append((pvp_rated["impact_rating"], pvp_battles))
            pvp_api_rating_pairs.append((pvp_rated["api_impact_rating"], pvp_battles))

            acc = by_type.setdefault(
                stype, {"battles": 0, "wins": 0, "damage": 0, "frags": 0, "pr_rows": [], "rating_pairs": []}
            )
            acc["battles"] += pvp_battles
            acc["wins"] += b["wins"]
            acc["damage"] += b["damage_dealt"]
            acc["frags"] += b["frags"]
            acc["pr_rows"].append((sid, pvp_battles, b["damage_dealt"], b["frags"], b["wins"]))
            acc["rating_pairs"].append((pvp_rated["impact_rating"], pvp_battles))

            ship_pr = classify_pr(
                calculate_pr_single_ship(
                    pvp_battles, b["damage_dealt"], b["frags"], b["wins"], expected_map.get(sid)
                )
            )
            wr = b["wins"] / pvp_battles * 100.0
            top_ships.append(
                {
                    "ship_id": sid,
                    "name": meta.display_name(lang) if meta else f"#{sid}",
                    "tier": tier,
                    "ship_type": stype,
                    "battles": pvp_battles,
                    "win_rate": round(wr, 2),
                    "win_rate_color": win_rate_color(wr),
                    "avg_damage": int(round(b["damage_dealt"] / pvp_battles)),
                    "avg_frags": round(b["frags"] / pvp_battles, 2),
                    "pr": ship_pr.value,
                    "pr_color": ship_pr.color,
                    "impact_pr": pvp_rated["impact_pr"],
                    "impact_pr_color": pvp_rated["impact_pr_color"],
                    "impact_rating": pvp_rated["impact_rating"],
                    "impact_rating_color": pvp_rated["impact_rating_color"],
                    "signal_tier": pvp_rated["signal_tier"],
                    "expected_source": pvp_rated["expected_source"],
                    "matched_battles": pvp_rated["matched_battles"],
                }
            )

        for mode in TRACKED_MODES:
            mb = extract_mode_bucket(entry, mode)
            mb_battles = mb["battles"]
            if mb_battles <= 0:
                continue
            mode_pr_rows[mode].append((sid, mb_battles, mb["damage_dealt"], mb["frags"], mb["wins"]))
            if mode.startswith("pvp") and pvp_rated is not None and mb_battles == pvp_battles:
                mode_rating_pairs[mode].append((pvp_rated["impact_rating"], mb_battles))
            else:
                mode_scores = rank_scores if mode == "rank_solo" else None
                m_rated = _rate_ship_bucket(
                    ship_id=sid,
                    battles=mb_battles,
                    wins=mb["wins"],
                    damage=mb["damage_dealt"],
                    frags=mb["frags"],
                    spotting=mb["damage_scouting"],
                    potential=mb["art_agro"] + mb["torpedo_agro"],
                    planes=mb["planes_killed"],
                    survived=mb["survived_battles"],
                    expected_map=expected_map,
                    ships_meta=ships_meta,
                    population_baselines=population_baselines,
                    scores_by_ship=mode_scores,
                    mode=mode,
                    **_bucket_utility_averages(mb),
                )
                mode_rating_pairs[mode].append((m_rated["impact_rating"], mb_battles))

    normalized = summarize_ship_normalized_pr(
        [row for group in by_type.values() for row in group["pr_rows"]], expected_map, ships_meta
    )
    pvp.update(pr_int=pvp["pr"], **_ship_norm_fields(normalized))
    _apply_weighted_impact_rating(pvp, pvp_rating_pairs)
    pvp["api_impact_rating"] = _weighted_rating_value(pvp_api_rating_pairs)

    for mode in TRACKED_MODES:
        m_summary = modes[mode]
        if m_summary["battles"] > 0 and mode_pr_rows[mode]:
            m_norm = summarize_ship_normalized_pr(mode_pr_rows[mode], expected_map, ships_meta)
            m_summary.update(**_ship_norm_fields(m_norm))
            _apply_weighted_impact_rating(m_summary, mode_rating_pairs[mode])

    class_summary = []
    for stype in ("Battleship", "Cruiser", "Destroyer", "AirCarrier", "Submarine"):
        if stype not in by_type:
            continue
        acc = by_type[stype]
        b_cnt = acc["battles"]
        wr = acc["wins"] / b_cnt * 100.0
        pr_info = classify_pr(calculate_pr_aggregate(acc["pr_rows"], expected_map))
        class_normalized = summarize_ship_normalized_pr(acc["pr_rows"], expected_map, ships_meta)
        row_out = {
            "ship_type": stype,
            "battles": b_cnt,
            "win_rate": round(wr, 2),
            "win_rate_color": win_rate_color(wr),
            "avg_damage": int(round(acc["damage"] / b_cnt)),
            "avg_frags": round(acc["frags"] / b_cnt, 2),
            "pr": pr_info.value,
            "pr_color": pr_info.color,
            **_ship_norm_fields(class_normalized),
        }
        _apply_weighted_impact_rating(row_out, acc["rating_pairs"])
        class_summary.append(row_out)

    top_ships.sort(key=lambda s: s["battles"], reverse=True)
    max_tier_battles = max(by_tier.values()) if by_tier else 1
    tier_bars = [
        {"tier": t, "battles": cnt, "pct": round(cnt / max(1, max_tier_battles) * 100.0, 1)}
        for t, cnt in by_tier.items()
    ]

    last_bt = int(account_info.get("last_battle_time") or 0)
    last_bt_str = (
        datetime.fromtimestamp(last_bt, tz=UTC).strftime("%Y-%m-%d %H:%M UTC")
        if last_bt > 0
        else "-"
    )

    return {
        "realm": realm,
        "account_id": int(account_info.get("account_id") or 0),
        "nickname": str(account_info.get("nickname") or ""),
        "clan_tag": str(clan_info.get("tag") or "") if clan_info else "",
        "clan_name": str(clan_info.get("name") or "") if clan_info else "",
        "last_battle_str": last_bt_str,
        "pvp": pvp,
        "modes": modes,
        "class_summary": class_summary,
        "pr_provenance": _pr_provenance(normalized, baseline_meta),
        "tier_bars": tier_bars,
        "top_ships": top_ships[:8],
    }


def build_recent_stats_view(
    *,
    realm: str,
    account_id: int,
    nickname: str,
    clan_tag: str,
    days: int,
    since_date: str,
    current_snapshots: dict[int, dict[str, Any]],
    baseline_ships: dict[int, dict[str, Any]],
    ships_meta: dict[int, ShipMeta],
    expected_map: dict[int, ExpectedShipValues],
    lang: str = "zh",
    baseline_meta: dict[str, Any] | None = None,
    population_baselines: dict[int, dict[str, float]] | None = None,
    match_scores: list[dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    """Compute recent delta across ships between baseline snapshot and current cumulative stats."""
    total_battles = total_wins = total_surv = total_dmg = total_frags = total_xp = 0
    pr_rows: list[tuple[int, int, float, float, float]] = []
    ship_rows: list[dict[str, Any]] = []
    rating_pairs: list[tuple[float | None, int]] = []
    api_rating_pairs: list[tuple[float | None, int]] = []
    scores_by_ship = _group_match_scores(match_scores, mode="pvp")

    for sid, cur_ship in current_snapshots.items():
        cur_pvp = cur_ship.get("pvp") or {}
        base_pvp = (baseline_ships.get(sid) or {}).get("pvp") or {}
        base_battles = int(base_pvp.get("battles") or 0)
        b_delta = int(cur_pvp.get("battles") or 0) - base_battles
        if b_delta <= 0:
            continue
        w_delta = max(0, int(cur_pvp.get("wins") or 0) - int(base_pvp.get("wins") or 0))
        s_delta = max(0, int(cur_pvp.get("survived_battles") or 0) - int(base_pvp.get("survived_battles") or 0))
        d_delta = max(0, int(cur_pvp.get("damage_dealt") or 0) - int(base_pvp.get("damage_dealt") or 0))
        f_delta = max(0, int(cur_pvp.get("frags") or 0) - int(base_pvp.get("frags") or 0))
        x_delta = max(0, int(cur_pvp.get("xp") or 0) - int(base_pvp.get("xp") or 0))

        # Only subtract utility/objective counters when the baseline snapshot also recorded them
        # (or the ship had 0 baseline battles), so legacy sparse snapshots never inject lifetime totals.
        spot_delta = (
            max(0, int(cur_pvp.get("damage_scouting") or 0) - int(base_pvp.get("damage_scouting") or 0))
            if (base_battles == 0 or "damage_scouting" in base_pvp)
            else 0
        )
        pot_delta = (
            max(
                0,
                (int(cur_pvp.get("art_agro") or 0) + int(cur_pvp.get("torpedo_agro") or 0))
                - (int(base_pvp.get("art_agro") or 0) + int(base_pvp.get("torpedo_agro") or 0)),
            )
            if (base_battles == 0 or "art_agro" in base_pvp or "torpedo_agro" in base_pvp)
            else 0
        )
        planes_delta = (
            max(0, int(cur_pvp.get("planes_killed") or 0) - int(base_pvp.get("planes_killed") or 0))
            if (base_battles == 0 or "planes_killed" in base_pvp)
            else 0
        )
        utility_avg: dict[str, float] = {}
        for field in ("capture_points", "dropped_capture_points"):
            if field in cur_pvp and (base_battles == 0 or field in base_pvp):
                delta_val = max(0, int(cur_pvp.get(field) or 0) - int(base_pvp.get(field) or 0))
                utility_avg[field] = delta_val / b_delta

        total_battles += b_delta
        total_wins += w_delta
        total_surv += s_delta
        total_dmg += d_delta
        total_frags += f_delta
        total_xp += x_delta
        pr_rows.append((sid, b_delta, d_delta, f_delta, w_delta))

        meta = ships_meta.get(sid)
        spr = classify_pr(calculate_pr_single_ship(b_delta, d_delta, f_delta, w_delta, expected_map.get(sid)))
        swr = w_delta / b_delta * 100.0
        ship_rated = _rate_ship_bucket(
            ship_id=sid,
            battles=b_delta,
            wins=w_delta,
            damage=d_delta,
            frags=f_delta,
            spotting=spot_delta,
            potential=pot_delta,
            planes=planes_delta,
            survived=s_delta,
            expected_map=expected_map,
            ships_meta=ships_meta,
            population_baselines=population_baselines,
            scores_by_ship=scores_by_ship,
            **utility_avg,
        )
        rating_pairs.append((ship_rated["impact_rating"], b_delta))
        api_rating_pairs.append((ship_rated["api_impact_rating"], b_delta))
        ship_rows.append(
            {
                "ship_id": sid,
                "name": meta.display_name(lang) if meta else f"#{sid}",
                "tier": meta.tier if meta else 0,
                "ship_type": meta.ship_type if meta else "",
                "battles": b_delta,
                "win_rate": round(swr, 2),
                "win_rate_color": win_rate_color(swr),
                "avg_damage": int(round(d_delta / b_delta)),
                "avg_frags": round(f_delta / b_delta, 2),
                "avg_xp": int(round(x_delta / b_delta)),
                "pr": spr.value,
                "pr_color": spr.color,
                "impact_pr": ship_rated["impact_pr"],
                "impact_pr_color": ship_rated["impact_pr_color"],
                "impact_rating": ship_rated["impact_rating"],
                "impact_rating_color": ship_rated["impact_rating_color"],
                "signal_tier": ship_rated["signal_tier"],
                "expected_source": ship_rated["expected_source"],
                "matched_battles": ship_rated["matched_battles"],
            }
        )

    if total_battles <= 0:
        return None

    ship_rows.sort(key=lambda r: (r["battles"], r["avg_damage"]), reverse=True)
    pr_info = classify_pr(calculate_pr_aggregate(pr_rows, expected_map))
    normalized = summarize_ship_normalized_pr(pr_rows, expected_map, ships_meta)
    summary_norm = _ship_norm_fields(normalized)
    _apply_weighted_impact_rating(summary_norm, rating_pairs)
    summary_norm["api_impact_rating"] = _weighted_rating_value(api_rating_pairs)

    wr = total_wins / total_battles * 100.0
    deaths = max(1, total_battles - total_surv)
    return {
        "realm": realm,
        "account_id": account_id,
        "nickname": nickname,
        "clan_tag": clan_tag,
        "days": days,
        "since_date": since_date,
        "pr_provenance": _pr_provenance(normalized, baseline_meta),
        "summary": {
            "battles": total_battles,
            "wins": total_wins,
            "win_rate": round(wr, 2),
            "win_rate_color": win_rate_color(wr),
            "survival_rate": round(total_surv / total_battles * 100.0, 1),
            "avg_damage": int(round(total_dmg / total_battles)),
            "avg_frags": round(total_frags / total_battles, 2),
            "kd": round(total_frags / deaths, 2),
            "avg_xp": int(round(total_xp / total_battles)),
            "pr": pr_info.value,
            "pr_tier_key": pr_info.tier_key,
            "pr_color": pr_info.color,
            "pr_next": pr_info.next_value,
            "pr_int": pr_info.value,
            **summary_norm,
        },
        "ships": ship_rows[:12],
    }
