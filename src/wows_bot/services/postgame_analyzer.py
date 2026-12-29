"""Deterministic Post-Game Combat Analyzer, Tier B Timeline Verifier, Fact Sheet & Fallback Summary v2."""

from __future__ import annotations

import hashlib
import json
import math
from typing import Any

from wows_bot.db.repository import ShipMeta
from wows_bot.services.match_modes import is_ranked
from wows_bot.services.ship_profiles import ResolvedShipProfile, resolve_ship_profile

FACT_SHEET_SCHEMA_VERSION = 2

DEATH_WEAPON_LABELS: dict[str, tuple[str, str]] = {
    "ARTILLERY": ("火炮", "artillery"),
    "ATBA": ("副炮", "secondaries"),
    "ATBA_AP": ("副炮AP", "AP secondaries"),
    "ATBA_HE": ("副炮HE", "HE secondaries"),
    "ATBA_CS": ("副炮SAP", "SAP secondaries"),
    "TORPEDO": ("鱼雷", "torpedoes"),
    "TORPEDO_DEEP": ("深水鱼雷", "deepwater torpedoes"),
    "TORPEDO_HOMING": ("声呐引导鱼雷", "homing torpedoes"),
    "TORPEDO_SUB": ("潜艇鱼雷", "submarine torpedoes"),
    "BOMB": ("航空炸弹", "aircraft bombs"),
    "BOMB_AP": ("航空AP炸弹", "AP bombs"),
    "BOMB_HE": ("航空HE炸弹", "HE bombs"),
    "TBOMB": ("空投鱼雷", "aerial torpedoes"),
    "BURNING": ("起火", "fire"),
    "RAM": ("撞击", "ramming"),
    "TERRAIN": ("地形", "terrain"),
    "FLOOD": ("进水", "flooding"),
    "MIRROR": ("反弹伤害", "mirror damage"),
    "SEA_MINE": ("水雷", "sea mine"),
    "DBOMB": ("深水炸弹", "depth charges"),
    "ADBOMB": ("反潜空袭", "ASW airstrike"),
    "ROCKET": ("航空火箭弹", "aircraft rockets"),
    "ROCKET_HE": ("航空HE火箭弹", "HE rockets"),
    "ROCKET_AP": ("航空AP火箭弹", "AP rockets"),
    "DETONATE": ("殉爆", "detonation"),
    "AP_SHELL": ("主炮AP", "AP shells"),
    "HE_SHELL": ("主炮HE", "HE shells"),
    "CS_SHELL": ("主炮SAP", "SAP shells"),
    "SKIP_BOMB": ("跳弹轰炸", "skip bombs"),
    "SKIP_BOMB_HE": ("HE跳弹轰炸", "HE skip bombs"),
    "SKIP_BOMB_AP": ("AP跳弹轰炸", "AP skip bombs"),
    "AIRSTRIKE": ("空袭", "airstrike"),
    "AIRSTRIKE_HE": ("空袭HE炸弹", "HE airstrike"),
    "AIRSTRIKE_AP": ("空袭AP炸弹", "AP airstrike"),
    "AIRSTRIKE_TBOMB": ("空袭鱼雷", "torpedo airstrike"),
    "AIRSTRIKE_ROCKET_HE": ("空袭火箭弹", "rocket airstrike"),
    "AIRSTRIKE_ROCKET_AP": ("空袭AP火箭弹", "AP rocket airstrike"),
    "AIRSTRIKE_SKIP_HE": ("空袭跳弹", "skip-bomb airstrike"),
    "AIRSTRIKE_SKIP_AP": ("空袭AP跳弹", "AP skip-bomb airstrike"),
    "SECTOR_WAVE": ("冲击波", "sector wave"),
    "MISSILE": ("导弹", "missile"),
}

FINISH_REASON_LABELS: dict[str, tuple[str, str]] = {
    "EXTERMINATION": ("一方全灭", "one side wiped out"),
    "SCORE": ("点数达标", "points"),
    "SCORE_EXCESS": ("点数达标", "points"),
    "SCORE_ZERO": ("点数归零", "zero points"),
    "BASE": ("占领基地", "base capture"),
    "TIMEOUT": ("时间到结算", "time limit"),
    "SCORE_ON_TIMEOUT": ("时间到点数结算", "points on timeout"),
    "MAIN_TASK_COMPLETE": ("主目标完成", "main objective complete"),
    "MAIN_TASK_FAILED": ("主目标失败", "main objective failed"),
}


def _weapon_label(raw: Any, lang: str) -> str | None:
    if not raw:
        return None
    key = str(raw).upper()
    if key == "NONE":
        return None
    pair = DEATH_WEAPON_LABELS.get(key)
    if pair is not None:
        return pair[0] if lang == "zh" else pair[1]
    return key.lower().replace("_", " ")


def battle_phase(t_sec: int | None, duration_sec: int, lang: str) -> str | None:
    """Coarse phase of the battle clock: early / mid / late (thirds of the actual duration)."""
    if t_sec is None or duration_sec <= 0:
        return None
    frac = max(0.0, min(1.0, t_sec / duration_sec))
    if frac < 1 / 3:
        return "前期" if lang == "zh" else "early"
    if frac < 2 / 3:
        return "中期" if lang == "zh" else "mid"
    return "后期" if lang == "zh" else "late"


def build_battle_arc(
    *,
    replay_results: dict[str, Any],
    replay_player: dict[str, Any],
    account_db_id: int,
    ships_meta: dict[int, Any],
    duration_sec: int,
    outcome: str,
    finish_reason: str | None,
    lang: str,
    extra_kills: list[tuple[int, int]] | None = None,
) -> list[dict[str, Any]]:
    """Time-ordered list of the subject's own key moments.

    In-battle alive counts come from `team_alive_curve` (measured after the whole second); final counts
    come from the roster's `survived` flags. Events sharing a second are flagged `same_second` because
    their relative order is unknown. A death without a usable time is left out of the ordered arc.
    """
    my_team = str(replay_player.get("team_id", 0))
    curve = sorted(replay_results.get("team_alive_curve") or [], key=lambda s: _safe_int(s.get("t"), 0))

    def alive_at(t: int) -> tuple[int | None, int | None]:
        snap = None
        for s in curve:
            if _safe_int(s.get("t"), 0) <= t:
                snap = s
            else:
                break
        if snap is None:
            return None, None
        teams = snap.get("teams") or {}
        mine = _safe_int(teams.get(my_team), 0)
        enemy = sum(_safe_int(v, 0) for k, v in teams.items() if k != my_team)
        return mine, enemy

    def ship_name(ship_id: int) -> str | None:
        meta = ships_meta.get(ship_id)
        return meta.display_name(lang) if meta else None

    events: list[dict[str, Any]] = []
    seen_victims: set[int] = set()
    for k in replay_results.get("kill_feed") or []:
        if _safe_int(k.get("killer_db_id"), -1) != account_db_id:
            continue
        t = _safe_int(k.get("t"), -1)
        if t < 0:
            continue
        v_acc = _safe_int(k.get("victim_account_db_id"), 0)
        if v_acc:
            seen_victims.add(v_acc)
        mine, enemy = alive_at(t)
        events.append({
            "t_sec": t, "phase": battle_phase(t, duration_sec, lang), "event": "you_sank",
            "ship": ship_name(_safe_int(k.get("victim_ship_id"), 0)),
            "team_alive_after": mine, "enemy_alive_after": enemy,
        })
    for v_acc, v_ship_id, t in (extra_kills or []):
        if t < 0 or (v_acc and v_acc in seen_victims):
            continue
        if v_acc:
            seen_victims.add(v_acc)
        mine, enemy = alive_at(t)
        events.append({
            "t_sec": t, "phase": battle_phase(t, duration_sec, lang), "event": "you_sank",
            "ship": ship_name(v_ship_id),
            "team_alive_after": mine, "enemy_alive_after": enemy,
        })
    death_t = _safe_int(replay_player.get("life_time_sec"), 0)
    if not replay_player.get("survived") and 0 < death_t <= duration_sec:
        mine, enemy = alive_at(death_t)
        events.append({
            "t_sec": death_t, "phase": battle_phase(death_t, duration_sec, lang), "event": "you_died",
            "team_alive_after": mine, "enemy_alive_after": enemy,
        })
    roster = replay_results.get("players") or []
    final_mine = sum(1 for rp in roster if str(rp.get("team_id")) == my_team and rp.get("survived"))
    final_enemy = sum(1 for rp in roster if str(rp.get("team_id")) != my_team and rp.get("survived"))
    events.append({
        "t_sec": duration_sec, "phase": battle_phase(duration_sec, duration_sec, lang), "event": "battle_end",
        "outcome": outcome, "finish_reason": finish_reason, "you_survived": bool(replay_player.get("survived")),
        "team_alive_final": final_mine, "enemy_alive_final": final_enemy,
    })
    events.sort(key=lambda e: e["t_sec"])
    counts: dict[int, int] = {}
    for e in events:
        counts[e["t_sec"]] = counts.get(e["t_sec"], 0) + 1
    for e in events:
        if counts[e["t_sec"]] > 1:
            e["same_second"] = True
    return [{k: v for k, v in e.items() if v is not None} for e in events]


def _finish_reason_label(raw: Any, lang: str) -> str | None:
    if not raw:
        return None
    key = str(raw).upper()
    pair = FINISH_REASON_LABELS.get(key)
    if pair is not None:
        return pair[0] if lang == "zh" else pair[1]
    return key.lower().replace("_", " ")
MAX_HP_POINTS = 256
MAX_DECODE_INTERVALS = 64
MAX_THREAT_EVENTS = 64
MAX_CONSUMABLE_EVENTS = 64
MAX_DAMAGE_BUCKETS = 64

VERIFIED_DROP_CAUSES: frozenset[str] = frozenset({
    "citadel",
    "torpedo",
    "sub_homing_torp",
    "dutch_airstrike",
    "asw_airstrike",
    "cv_airstrike",
})

VERIFIED_DOT_KINDS: frozenset[str] = frozenset({"fire", "flood", "fire_and_flood"})
VERIFIED_PURSUIT_DIRECTIONS: frozenset[str] = frozenset({"chasing", "being_chased"})


def _safe_int(v: Any, default: int = 0) -> int:
    if isinstance(v, bool) or v is None:
        return default
    try:
        f = float(v)
        if not math.isfinite(f):
            return default
        return int(round(f))
    except (TypeError, ValueError, OverflowError):
        return default


def _safe_float(v: Any, default: float = 0.0) -> float:
    if isinstance(v, bool) or v is None:
        return default
    try:
        val = float(v)
        return val if math.isfinite(val) else default
    except (TypeError, ValueError, OverflowError):
        return default


def _fmt_k(val: int, lang: str) -> str:
    if lang == "zh":
        if val >= 10000:
            return f"{val / 10000:.2f}万".rstrip("0").rstrip(".")
        return f"{val:,}"
    if val >= 1000:
        return f"{val / 1000:.1f}k"
    return f"{val:,}"


def _fmt_mmss(sec: int) -> str:
    sec = max(0, int(sec))
    return f"{sec // 60:02d}:{sec % 60:02d}"


def _in_same_interval(t_a: int, t_b: int, intervals: list[tuple[int, int]]) -> bool:
    return any(lo <= t_a <= hi and lo <= t_b <= hi for lo, hi in intervals)


def validate_and_derive_timeline(
    raw_timeline: dict[str, Any],
    *,
    player_row: dict[str, Any],
    duration_sec: int,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Server-side validation & derivation of Tier B `CombatTimelineV1` against stored Tier A data.

    Validates every signal independently (HP curve, damage buckets, agro buckets, threat events,
    motion-backed pursuit) so a valid damage total never certifies a broken HP curve and decoder
    gaps are never bridged into fake sustained HP loss.
    """
    max_hp = _safe_int(player_row.get("max_health"), 0)
    remained_hp = player_row.get("remained_hp")
    survived = bool(player_row.get("survived"))
    life_time_sec = _safe_int(player_row.get("life_time_sec"), 0)
    tier_a_damage = _safe_int(player_row.get("damage"), 0)
    tier_a_potential = _safe_int(player_row.get("potential"), 0)
    max_t_ms = max(1, (duration_sec + 30) * 1000)

    flags: dict[str, Any] = {
        "hp_curve_valid": False,
        "damage_buckets_valid": False,
        "agro_buckets_valid": False,
        "loadout_valid": False,
        "pursuit_valid": False,
    }
    derived: dict[str, Any] = {
        "schema_version": 1,
        "equipped_consumables": [],
        "self_hp_curve": [],
        "decode_intervals": [],
        "sustained_hp_loss": [],
        "sudden_hp_drops": [],
        "dot_pressure": [],
        "fatal_burst": None,
        "pursuit_direction": None,
        "damage_buckets": [],
        "consumables_used": [],
    }

    if not isinstance(raw_timeline, dict):
        return derived, flags

    # 1. Tier B-lite: equipped consumables from arena state
    raw_loadout = raw_timeline.get("equipped_consumables")
    if isinstance(raw_loadout, list) and len(raw_loadout) <= 16:
        clean_loadout = [
            str(c).strip().lower()[:32]
            for c in raw_loadout
            if isinstance(c, str) and c.strip()
        ]
        if clean_loadout:
            derived["equipped_consumables"] = list(dict.fromkeys(clean_loadout))
            flags["loadout_valid"] = True

    # 2. Contiguous decode intervals
    raw_intervals = raw_timeline.get("decode_intervals")
    intervals: list[tuple[int, int]] = []
    if isinstance(raw_intervals, list) and 1 <= len(raw_intervals) <= MAX_DECODE_INTERVALS:
        prev_end = -1
        ok = True
        for item in raw_intervals:
            if not isinstance(item, dict):
                ok = False
                break
            lo = _safe_int(item.get("start_ms"), -1)
            hi = _safe_int(item.get("end_ms"), -1)
            if lo < 0 or hi < lo or hi > max_t_ms or lo < prev_end:
                ok = False
                break
            intervals.append((lo, hi))
            prev_end = hi
        if not ok:
            intervals = []

    # 3. Self HP curve validation (strictly ordered timestamps, explicit intervals, cross-checked vs Tier A)
    raw_hp = raw_timeline.get("self_hp_curve")
    hp_points: list[dict[str, int]] = []
    if isinstance(raw_hp, list) and 2 <= len(raw_hp) <= MAX_HP_POINTS and max_hp > 0 and intervals:
        hp_cap = int(max_hp * 1.05) + 100
        ok = True
        for pt in raw_hp:
            if not isinstance(pt, dict):
                ok = False
                break
            t_ms = _safe_int(pt.get("t_ms"), -1)
            hp = _safe_int(pt.get("hp"), -1)
            if t_ms < 0 or t_ms > max_t_ms or hp < 0 or hp > hp_cap:
                ok = False
                break
            if hp_points and t_ms < hp_points[-1]["t_ms"]:
                ok = False
                break
            # Deterministically coalesce same-timestamp points while preserving min/last
            if hp_points and t_ms == hp_points[-1]["t_ms"]:
                hp_points[-1]["hp"] = min(hp_points[-1]["hp"], hp)
            else:
                hp_points.append({"t_ms": t_ms, "hp": hp})
        if ok and len(hp_points) >= 2:
            last_pt = hp_points[-1]
            covers_end = (
                (not survived and life_time_sec > 0 and last_pt["t_ms"] >= (life_time_sec - 15) * 1000)
                or (survived and last_pt["t_ms"] >= max(0, duration_sec - 30) * 1000)
            )
            final_hp_ok = True
            if covers_end and remained_hp is not None:
                tol = max(500, int(max_hp * 0.08))
                if abs(last_pt["hp"] - int(remained_hp)) > tol:
                    final_hp_ok = False
            if covers_end and not survived and last_pt["hp"] > max(500, int(max_hp * 0.05)):
                final_hp_ok = False
            if final_hp_ok:
                flags["hp_curve_valid"] = True
                derived["self_hp_curve"] = hp_points
                derived["decode_intervals"] = [{"start_ms": lo, "end_ms": hi} for lo, hi in intervals]

    # 4. Verified threat hit markers (independently reconciled against Tier A damage_received)
    tier_a_recv = _safe_int(player_row.get("damage_received"), 0)
    tier_a_recv_bd = player_row.get("received_damage_breakdown") or {}
    verified_hits: list[dict[str, Any]] = []
    raw_hits = raw_timeline.get("verified_hits")
    if isinstance(raw_hits, list) and len(raw_hits) <= MAX_THREAT_EVENTS and tier_a_recv > 0:
        for h in raw_hits:
            if not isinstance(h, dict):
                continue
            t_ms = _safe_int(h.get("t_ms"), -1)
            hp_lost = _safe_int(h.get("hp_lost"), 0)
            cause = str(h.get("cause") or "").strip().lower()
            if 0 <= t_ms <= max_t_ms and 0 < hp_lost <= int(tier_a_recv * 1.15) + 500 and cause in VERIFIED_DROP_CAUSES:
                verified_hits.append(
                    {
                        "t_ms": t_ms,
                        "hp_lost": min(hp_lost, max_hp or hp_lost),
                        "verified_cause": cause,
                        "hits": max(1, min(32, _safe_int(h.get("hits"), 1))),
                    }
                )

    # 5. Derive sudden_hp_drops, fatal_burst, and sustained_hp_loss from valid HP curve
    if flags["hp_curve_valid"] and max_hp > 0:
        abrupt_threshold = int(max_hp * 0.20)
        sudden_drops: list[dict[str, Any]] = []
        used_hit_indices: set[int] = set()

        # Group rapid drops within 2000ms inside the same contiguous interval
        i = 0
        while i < len(hp_points) - 1:
            j = i + 1
            start_hp = hp_points[i]["hp"]
            min_hp = start_hp
            min_j = i
            while j < len(hp_points) and hp_points[j]["t_ms"] - hp_points[i]["t_ms"] <= 2000:
                if not _in_same_interval(hp_points[i]["t_ms"], hp_points[j]["t_ms"], intervals):
                    break
                if hp_points[j]["hp"] < min_hp:
                    min_hp = hp_points[j]["hp"]
                    min_j = j
                j += 1
            drop = start_hp - min_hp
            if drop >= abrupt_threshold and min_j > i:
                t_start = hp_points[i]["t_ms"]
                t_end = hp_points[min_j]["t_ms"]
                cause: str | None = None
                for h_idx, vh in enumerate(verified_hits):
                    if h_idx not in used_hit_indices and (t_start - 1500) <= vh["t_ms"] <= (t_end + 1500):
                        cause = vh["verified_cause"]
                        used_hit_indices.add(h_idx)
                        break
                drop_ev: dict[str, Any] = {
                    "start_ms": t_start,
                    "end_ms": t_end,
                    "hp_lost": drop,
                    "hp_lost_pct": round(drop / max_hp * 100.0, 1),
                }
                if cause:
                    drop_ev["verified_cause"] = cause
                sudden_drops.append(drop_ev)
                i = min_j
            else:
                i += 1

        # Retain independently verified citadel/torpedo/airstrike hits even if <20% max HP
        for h_idx, vh in enumerate(verified_hits):
            if h_idx not in used_hit_indices:
                sudden_drops.append(
                    {
                        "start_ms": vh["t_ms"],
                        "end_ms": vh["t_ms"],
                        "hp_lost": vh["hp_lost"],
                        "hp_lost_pct": round(vh["hp_lost"] / max_hp * 100.0, 1),
                        "verified_cause": vh["verified_cause"],
                        "hits": vh["hits"],
                    }
                )
        sudden_drops.sort(key=lambda d: d["start_ms"])
        derived["sudden_hp_drops"] = sudden_drops[:16]

        # Fatal burst detection (>=75% max HP lost within <=10s ending in death)
        if not survived and hp_points[-1]["hp"] == 0:
            death_t = hp_points[-1]["t_ms"]
            window_pts = [
                p for p in hp_points
                if death_t - 10_000 <= p["t_ms"] <= death_t and _in_same_interval(p["t_ms"], death_t, intervals)
            ]
            if window_pts:
                peak_hp = max(p["hp"] for p in window_pts)
                if peak_hp / max_hp >= 0.75:
                    first_peak = next(p for p in window_pts if p["hp"] == peak_hp)
                    derived["fatal_burst"] = {
                        "start_ms": first_peak["t_ms"],
                        "end_ms": death_t,
                        "hp_lost": peak_hp,
                        "hp_lost_pct": round(peak_hp / max_hp * 100.0, 1),
                        "window_sec": max(1, int(round((death_t - first_peak["t_ms"]) / 1000.0))),
                    }

        # Sustained HP loss detection per contiguous decode interval:
        # >=2 min contiguous window, bounded sample gaps (<=30s per step), observed HP loss across
        # >=50% of 10s buckets, net loss >=25% max HP after subtracting abrupt drops.
        sustained_list: list[dict[str, Any]] = []
        max_step_gap_ms = 30_000
        for lo, hi in intervals:
            seg_pts = [p for p in hp_points if lo <= p["t_ms"] <= hi]
            if len(seg_pts) < 6 or (seg_pts[-1]["t_ms"] - seg_pts[0]["t_ms"]) < 120_000:
                continue
            # Split further on any internal unsampled gap > 30s so a single 300s jump is never sustained
            dense_runs: list[list[dict[str, int]]] = [[seg_pts[0]]]
            for pt in seg_pts[1:]:
                if pt["t_ms"] - dense_runs[-1][-1]["t_ms"] > max_step_gap_ms:
                    dense_runs.append([pt])
                else:
                    dense_runs[-1].append(pt)
            for run in dense_runs:
                if len(run) < 6 or (run[-1]["t_ms"] - run[0]["t_ms"]) < 120_000:
                    continue
                t0, t1 = run[0]["t_ms"], run[-1]["t_ms"]
                dur_ms = t1 - t0
                gross_lost = 0
                healed = 0
                losing_buckets: set[int] = set()
                for k in range(len(run) - 1):
                    delta = run[k + 1]["hp"] - run[k]["hp"]
                    if delta < 0:
                        gross_lost += -delta
                        losing_buckets.add((run[k + 1]["t_ms"] - t0) // 10_000)
                    elif delta > 0:
                        healed += delta
                total_buckets = max(1, (dur_ms + 9_999) // 10_000)
                if len(losing_buckets) / total_buckets < 0.50:
                    continue
                abrupt_in_span = sum(
                    d["hp_lost"]
                    for d in sudden_drops
                    if t0 <= d["start_ms"] <= t1 and d["hp_lost"] >= abrupt_threshold
                )
                net_loss_raw = max(0, run[0]["hp"] - run[-1]["hp"])
                sustained_net = max(0, net_loss_raw - abrupt_in_span)
                if sustained_net < int(max_hp * 0.25):
                    continue
                sustained_list.append(
                    {
                        "start_ms": t0,
                        "end_ms": t1,
                        "start_hp": run[0]["hp"],
                        "end_hp": run[-1]["hp"],
                        "gross_hp_lost": gross_lost,
                        "healed_hp": healed,
                        "abrupt_hp_excluded": abrupt_in_span,
                        "net_hp_lost": net_loss_raw,
                        "sustained_net_hp_lost": sustained_net,
                        "duration_sec": int(round(dur_ms / 1000.0)),
                    }
                )
        derived["sustained_hp_loss"] = sustained_list[:4]

    # 6. Verified DoT episodes (reconciled against Tier A fire/flood received damage)
    tier_a_dot = _safe_int(tier_a_recv_bd.get("fire"), 0) + _safe_int(tier_a_recv_bd.get("flood"), 0)
    raw_dots = raw_timeline.get("dot_pressure")
    if isinstance(raw_dots, list) and len(raw_dots) <= 16 and tier_a_recv > 0:
        dots: list[dict[str, Any]] = []
        dot_cap = tier_a_dot if tier_a_dot > 0 else tier_a_recv
        for d in raw_dots:
            if not isinstance(d, dict):
                continue
            dk = str(d.get("dot_kind") or d.get("kind") or "").strip().lower()
            s_ms = _safe_int(d.get("start_ms"), -1)
            e_ms = _safe_int(d.get("end_ms"), -1)
            hp_lost = _safe_int(d.get("hp_lost"), 0)
            if dk in VERIFIED_DOT_KINDS and 0 <= s_ms <= e_ms <= max_t_ms and 0 < hp_lost <= int(dot_cap * 1.15) + 500:
                dots.append(
                    {
                        "dot_kind": dk,
                        "start_ms": s_ms,
                        "end_ms": e_ms,
                        "duration_sec": max(1, int(round((e_ms - s_ms) / 1000.0))),
                        "hp_lost": min(hp_lost, max_hp or hp_lost),
                        "dcp_on_cooldown": bool(d.get("dcp_on_cooldown")),
                    }
                )
        derived["dot_pressure"] = dots

    # 7. Motion-verified pursuit direction (ONLY accepted with explicit motion evidence & valid HP curve)
    raw_pursuit = raw_timeline.get("pursuit_direction")
    if isinstance(raw_pursuit, dict) and flags["hp_curve_valid"]:
        direction = str(raw_pursuit.get("direction") or "").strip().lower()
        motion_samples = _safe_int(raw_pursuit.get("motion_samples"), 0)
        s_ms = _safe_int(raw_pursuit.get("start_ms"), -1)
        e_ms = _safe_int(raw_pursuit.get("end_ms"), -1)
        if (
            direction in VERIFIED_PURSUIT_DIRECTIONS
            and motion_samples >= 6
            and 0 <= s_ms < e_ms <= max_t_ms
            and (e_ms - s_ms) >= 60_000
        ):
            flags["pursuit_valid"] = True
            derived["pursuit_direction"] = {
                "direction": direction,
                "start_ms": s_ms,
                "end_ms": e_ms,
                "duration_sec": int(round((e_ms - s_ms) / 1000.0)),
                "opponent_ship_id": _safe_int(raw_pursuit.get("opponent_ship_id"), 0) or None,
            }

    # 8. Damage & potential-damage 60s buckets (independently cross-checked vs Tier A totals)
    raw_buckets = raw_timeline.get("self_damage_buckets")
    if isinstance(raw_buckets, list) and 1 <= len(raw_buckets) <= MAX_DAMAGE_BUCKETS:
        clean_buckets: list[dict[str, int]] = []
        ok = True
        sum_dealt = 0
        sum_pot = 0
        for b in raw_buckets:
            if not isinstance(b, dict):
                ok = False
                break
            t_sec = _safe_int(b.get("t"), -1)
            if t_sec < 0 or t_sec > duration_sec + 60:
                ok = False
                break
            dealt = max(0, _safe_int(b.get("dealt"), 0))
            rec = max(0, _safe_int(b.get("received"), 0))
            p_art = max(0, _safe_int(b.get("pot_art"), 0))
            p_tpd = max(0, _safe_int(b.get("pot_tpd"), 0))
            p_air = max(0, _safe_int(b.get("pot_air"), 0))
            p_db = max(0, _safe_int(b.get("pot_dbomb"), 0))
            sum_dealt += dealt
            sum_pot += p_art + p_tpd + p_air + p_db
            clean_buckets.append(
                {
                    "t": t_sec,
                    "dealt": dealt,
                    "received": rec,
                    "pot_art": p_art,
                    "pot_tpd": p_tpd,
                    "pot_air": p_air,
                    "pot_dbomb": p_db,
                }
            )
        if ok and clean_buckets:
            if tier_a_damage == 0 or abs(sum_dealt - tier_a_damage) <= max(500, int(tier_a_damage * 0.15)):
                flags["damage_buckets_valid"] = True
            if tier_a_potential == 0 or abs(sum_pot - tier_a_potential) <= max(10_000, int(tier_a_potential * 0.15)):
                flags["agro_buckets_valid"] = True
            if flags["damage_buckets_valid"] or flags["agro_buckets_valid"]:
                derived["damage_buckets"] = clean_buckets

    return derived, flags


def compute_battle_key(match_doc: dict[str, Any], replay_results: dict[str, Any] | None = None) -> str:
    """Canonical battle key shared across all squadmates & clients (1 summary per player per battle)."""
    realm = str(match_doc.get("realm") or "na").lower()
    if replay_results and int(replay_results.get("arena_unique_id") or 0) > 0:
        from wows_bot.services.replay_results import roster_key

        players = replay_results.get("players") or []
        rkey = roster_key(realm, [(str(p.get("name") or ""), int(p.get("ship_id") or 0)) for p in players])
        return f"arena:{realm}:{rkey}:{int(replay_results['arena_unique_id'])}"
    corr = str(match_doc.get("correlation_key") or match_doc.get("id") or "")
    return f"corr:{realm}:{corr}"


def build_match_fact_sheet(
    *,
    match_doc: dict[str, Any],
    player_view: dict[str, Any],
    replay_results: dict[str, Any] | None,
    timeline_row: dict[str, Any] | None,
    ships_meta: dict[int, ShipMeta],
    lang: str = "zh",
    population_baselines: dict[int, dict[str, float]] | None = None,
) -> tuple[dict[str, Any], ResolvedShipProfile, list[str], str]:
    """Build the verified, evidence-indexed MatchFactSheet, ResolvedShipProfile, canonical tags, and input_revision."""
    account_db_id = int(player_view.get("account_id") or 0)
    ship_id = int(player_view.get("ship_id") or 0)
    ship_meta = ships_meta.get(ship_id)
    post_status = str(player_view.get("post_status") or "")
    is_hidden = bool(player_view.get("hidden_profile")) or post_status == "hidden"

    replay_player: dict[str, Any] | None = None
    if replay_results:
        for rp in replay_results.get("players") or []:
            if int(rp.get("account_db_id") or 0) == account_db_id and account_db_id > 0:
                replay_player = rp
                break

    timeline_data: dict[str, Any] = {}
    timeline_flags: dict[str, Any] = {}
    if isinstance(timeline_row, dict):
        timeline_data = timeline_row.get("timeline") or {}
        timeline_flags = timeline_row.get("signal_flags") or {}

    equipped_consumables = (
        timeline_data.get("equipped_consumables") if timeline_flags.get("loadout_valid") else None
    )
    profile = resolve_ship_profile(
        ship_meta,
        ship_id=ship_id,
        ship_name_en=str(player_view.get("ship_name_en") or player_view.get("ship_name") or ""),
        ship_name_zh=str(player_view.get("ship_name_zh") or ""),
        tier=_safe_int(player_view.get("ship_tier"), 0),
        ship_type=str(player_view.get("ship_type") or ""),
        nation=str(player_view.get("ship_nation") or ""),
        equipped_consumables=equipped_consumables,
    )

    if replay_player is not None and (timeline_flags.get("hp_curve_valid") or timeline_flags.get("damage_buckets_valid")):
        data_tier = "replay_timeline"
    elif replay_player is not None:
        data_tier = "replay_results"
    elif post_status == "diluted":
        data_tier = "wg_api_diluted"
    else:
        data_tier = "wg_api_exact"

    duration_sec = _safe_int((replay_results or {}).get("duration_sec"), 0)
    battle_ctx = (replay_results or {}).get("battle_context") or {}
    game_mode = battle_ctx.get("game_mode")
    is_standard_pvp = game_mode in (None, 7) and str(match_doc.get("match_group") or "pvp").startswith(("pvp", "rank"))

    # Team collapse detection purely from Tier A team_alive_curve!
    team_collapse_before_death = False
    collapse_gap = 3 if is_ranked(match_doc.get("match_group")) else 4  # of 7 and 12 ships
    if is_standard_pvp and replay_results and replay_player and not replay_player.get("survived"):
        death_t = _safe_int(replay_player.get("life_time_sec"), 0)
        my_team = str(replay_player.get("team_id", 0))
        for snap in replay_results.get("team_alive_curve") or []:
            if _safe_int(snap.get("t"), 0) < death_t:
                teams = snap.get("teams") or {}
                my_alive = _safe_int(teams.get(my_team), 0)
                enemy_alive = sum(_safe_int(v, 0) for k, v in teams.items() if k != my_team)
                if enemy_alive - my_alive >= collapse_gap:
                    team_collapse_before_death = True
                    break

    evidence: list[dict[str, Any]] = []
    ev_counter = 0

    def add_ev(kind: str, **fields: Any) -> str:
        nonlocal ev_counter
        ev_counter += 1
        eid = f"E{ev_counter}"
        evidence.append({"id": eid, "kind": kind, **{k: v for k, v in fields.items() if v is not None}})
        return eid

    damage = _safe_int(replay_player.get("damage") if replay_player else player_view.get("actual_damage"), 0)
    frags = _safe_int(replay_player.get("frags") if replay_player else player_view.get("actual_frags"), 0)
    spotting = _safe_int(replay_player.get("spotting") if replay_player else player_view.get("actual_spotting"), 0)
    potential = _safe_int(replay_player.get("potential") if replay_player else player_view.get("actual_potential"), 0)
    planes = _safe_int(replay_player.get("planes") if replay_player else player_view.get("actual_planes"), 0)
    survived = bool(replay_player.get("survived")) if replay_player is not None else player_view.get("actual_survived")

    if replay_player is not None:
        shots_m = _safe_int(replay_player.get("shots_main"), 0)
        hits_m = _safe_int(replay_player.get("hits_main"), 0)
        acc = round(hits_m / shots_m * 100.0, 1) if shots_m >= 10 else None
        ribbons_map = replay_player.get("ribbons") or {}
        add_ev(
            "offense_total",
            damage=damage,
            frags=frags,
            accuracy_pct=acc,
            weapons=replay_player.get("damage_breakdown") or {},
            citadels=_safe_int(ribbons_map.get("citadel"), 0) or None,
            fires_set=_safe_int(ribbons_map.get("burn"), 0) or None,
            floods_caused=_safe_int(ribbons_map.get("flood"), 0) or None,
        )
    else:
        add_ev(
            "wg_api_totals",
            damage=damage,
            frags=frags,
            spotting_damage=spotting,
            potential=potential,
            planes_killed=planes or None,
        )

    # Own kills with battle-clock time (Tier A kill_feed) so the narrative can follow the real order.
    # Indexed by victim *account* id only: vehicle ids live in a different id space.
    own_kill_t: dict[int, int] = {}
    if replay_results and replay_player:
        for k in replay_results.get("kill_feed") or []:
            if _safe_int(k.get("killer_db_id"), -1) == account_db_id:
                victim = _safe_int(k.get("victim_account_db_id"), 0)
                if victim:
                    own_kill_t[victim] = _safe_int(k.get("t"), 0)

    # Per-victim interactions (from perspectives if available)
    dd_damage_dealt = 0
    dd_killed = 0
    extra_own_kills: list[tuple[int, int, int]] = []
    if replay_results and replay_player:
        veh_to_player = {
            rp.get("vehicle_id"): rp
            for rp in (replay_results.get("players") or [])
            if rp.get("vehicle_id") is not None
        }
        edges: list[dict[str, Any]] = []
        for p_blob in (replay_results.get("perspectives") or {}).values():
            if isinstance(p_blob, dict):
                cand = (p_blob.get("interactions_dealt") or {}).get(str(account_db_id))
                if cand:
                    edges = cand
                    break
        # Supplement unspotted/post-mortem kills where kill_feed had killer_db_id == 0.
        for edge in edges:
            if not edge.get("killed"):
                continue
            tgt = veh_to_player.get(edge.get("target_veh_id"))
            if not tgt or tgt.get("survived"):
                continue
            v_acc = _safe_int(tgt.get("account_db_id"), 0)
            v_t = _safe_int(tgt.get("life_time_sec"), 0)
            if v_acc and v_t > 0 and v_acc not in own_kill_t:
                own_kill_t[v_acc] = v_t
                extra_own_kills.append((v_acc, _safe_int(tgt.get("ship_id"), 0), v_t))
        for edge in edges[:5]:
            tgt = veh_to_player.get(edge.get("target_veh_id"))
            if not tgt:
                continue
            t_meta = ships_meta.get(int(tgt.get("ship_id") or 0))
            t_name = t_meta.display_name(lang) if t_meta else f"Ship-{tgt.get('ship_id')}"
            t_cls = t_meta.ship_type if t_meta else "Unknown"
            t_dmg = _safe_int(edge.get("damage_total"), 0)
            if t_dmg <= 0 and not edge.get("killed"):
                continue  # spotting-only edge: nothing to narrate
            if t_cls == "Destroyer":
                dd_damage_dealt += t_dmg
                if edge.get("killed"):
                    dd_killed += 1
            # `tgt` was resolved through the roster's vehicle id; the kill is looked up by its account id.
            kill_t = own_kill_t.get(_safe_int(tgt.get("account_db_id"), 0)) if edge.get("killed") else None
            add_ev(
                "victim",
                ship=t_name,
                ship_class=t_cls,
                damage=t_dmg,
                killed=bool(edge.get("killed")),
                kill_t_sec=kill_t,
                kill_phase=battle_phase(kill_t, duration_sec, lang) if kill_t is not None else None,
                citadels=edge.get("citadels"),
                fires=edge.get("fires"),
                floods=edge.get("floods"),
                weapons=sorted((edge.get("damage_by_type") or {}).keys()),
            )

    # Tanking, healing, received threats & killer
    max_hp = _safe_int((replay_player or {}).get("max_health"), 0)
    dmg_recv = _safe_int((replay_player or {}).get("damage_received"), 0)
    healed_min = (replay_player or {}).get("healed_hp_min")
    if replay_player and (dmg_recv > 0 or healed_min):
        add_ev(
            "tanking_heal",
            max_hp=max_hp or None,
            damage_received=dmg_recv,
            healed_hp_min=healed_min,
            received_by_weapon=replay_player.get("received_damage_breakdown") or {},
        )

    threats = (replay_player or {}).get("received_threat_subtypes") or {}
    if threats:
        add_ev("threat_received", **threats)

    # Potential damage breakdown
    pot_bd = (replay_player or {}).get("potential_breakdown") or {}
    if potential > 0 and pot_bd:
        add_ev(
            "potential_total",
            total=potential,
            artillery=pot_bd.get("artillery", 0),
            torpedo=pot_bd.get("torpedo", 0),
            aircraft=pot_bd.get("aircraft", 0),
            depth_charge=pot_bd.get("depth_charge", 0),
        )

    # Tier B timeline facts (HP sustained loss, sudden drops, DoT episodes, fatal burst, pursuit)
    if timeline_flags.get("hp_curve_valid"):
        for span in timeline_data.get("sustained_hp_loss") or []:
            add_ev("sustained_hp_loss", **span)
        for drop in (timeline_data.get("sudden_hp_drops") or [])[:4]:
            add_ev("sudden_hp_drop", **drop)
        if timeline_data.get("fatal_burst"):
            fb = dict(timeline_data["fatal_burst"])
            if replay_player and replay_player.get("killer_weapon"):
                fb["killer_weapon"] = _weapon_label(replay_player["killer_weapon"], lang)
            add_ev("death_burst", **fb)

    for dot in (timeline_data.get("dot_pressure") or [])[:3]:
        add_ev("dot_pressure", **dot)
    if not (timeline_data.get("dot_pressure") or []) and max_hp > 0:
        dot_sum = _safe_int(threats.get("fire"), 0) + _safe_int(threats.get("flood"), 0)
        if dot_sum >= int(max_hp * 0.25):
            add_ev(
                "dot_pressure",
                dot_kind="fire_and_flood"
                if (threats.get("fire") and threats.get("flood"))
                else ("fire" if threats.get("fire") else "flood"),
                hp_lost=dot_sum,
            )

    if timeline_flags.get("pursuit_valid") and timeline_data.get("pursuit_direction"):
        pd = dict(timeline_data["pursuit_direction"])
        opp_sid = pd.pop("opponent_ship_id", None)
        if opp_sid and opp_sid in ships_meta:
            pd["opponent_ship"] = ships_meta[opp_sid].display_name(lang)
        add_ev("pursuit_direction", **pd)

    # Killer info (Tier A)
    if replay_player and not survived:
        killer_ship = None
        killer_wpn_lbl = _weapon_label(replay_player.get("killer_weapon"), lang)
        if replay_results:
            k_veh = _safe_int(replay_player.get("killer_veh_id"), 0)
            k_db = _safe_int(replay_player.get("killer_db_id"), 0)
            # When killer_db_id is 0 (e.g. killer unspotted on kill), infer uniquely from sibling
            # deaths sharing the same in-arena killer_veh_id.
            if k_db <= 0 and k_veh > 0:
                matched_dbs = {
                    _safe_int(rp.get("killer_db_id"), 0)
                    for rp in (replay_results.get("players") or [])
                    if _safe_int(rp.get("killer_veh_id"), 0) == k_veh
                    and _safe_int(rp.get("killer_db_id"), 0) > 0
                }
                if len(matched_dbs) == 1:
                    k_db = next(iter(matched_dbs))
            for rp in replay_results.get("players") or []:
                rp_veh = _safe_int(rp.get("vehicle_id"), 0)
                rp_db = _safe_int(rp.get("account_db_id"), 0)
                if (k_veh > 0 and rp_veh == k_veh) or (k_db > 0 and rp_db == k_db):
                    km = ships_meta.get(int(rp.get("ship_id") or 0))
                    killer_ship = km.display_name(lang) if km else None
                    break
        if killer_ship is not None or killer_wpn_lbl is not None:
            add_ev(
                "death",
                at_sec=_safe_int(replay_player.get("life_time_sec"), 0),
                killer_ship=killer_ship,
                killer_weapon=killer_wpn_lbl,
            )

    # Chronological arc of the subject's own key moments (kills, death, end) with phases.
    if replay_results and replay_player and duration_sec > 0:
        arc = build_battle_arc(
            replay_results=replay_results,
            replay_player=replay_player,
            account_db_id=account_db_id,
            ships_meta=ships_meta,
            duration_sec=duration_sec,
            outcome=str(match_doc.get("outcome") or "unknown"),
            finish_reason=_finish_reason_label(battle_ctx.get("finish_reason"), lang),
            lang=lang,
            extra_kills=extra_own_kills,
        )
        if arc:
            add_ev("battle_arc", events=arc)

    # Utility evidence (prefer Domination cp_* points when present, matching radar.py)
    if replay_player is not None:
        raw_cap = replay_player.get("cp_capture_points")
        if raw_cap is None or _safe_float(raw_cap, 0.0) <= 0:
            raw_cap = replay_player.get("capture_points")
        raw_def = replay_player.get("cp_dropped_points")
        if raw_def is None or _safe_float(raw_def, 0.0) <= 0:
            raw_def = replay_player.get("dropped_capture_points")
        cap_pts = _safe_int(raw_cap, 0)
        def_pts = _safe_int(raw_def, 0)
    else:
        cap_pts = _safe_int(player_view.get("actual_capture_points"), 0)
        def_pts = _safe_int(player_view.get("actual_dropped_capture_points"), 0)
    if spotting > 0 or cap_pts > 0 or def_pts > 0 or planes > 0:
        add_ev("utility", spotting_damage=spotting, cap_pts=cap_pts, def_pts=def_pts, planes_killed=planes)

    # Canonical percentile-scaled, ship-gated tags
    verified_tags = compute_canonical_tags(
        player_view=player_view,
        replay_player=replay_player,
        timeline_data=timeline_data,
        timeline_flags=timeline_flags,
        profile=profile,
        dd_damage_dealt=dd_damage_dealt,
        dd_killed=dd_killed,
        team_collapse_before_death=team_collapse_before_death,
        is_standard_pvp=is_standard_pvp,
        population_baselines=population_baselines,
    )

    subject_dict: dict[str, Any] = {
        "role": "self" if player_view.get("is_self") else "teammate",
        "rating_0_10": player_view.get("actual_rating"),
        "base_xp": player_view.get("actual_base_xp") or (replay_player or {}).get("raw_xp") or (replay_player or {}).get("xp"),
        "base_xp_team_rank": (player_view.get("actual_breakdown") or {}).get("base_xp_team_rank"),
        "survived": survived,
        "life_time_sec": _safe_int((replay_player or {}).get("life_time_sec"), 0) or None,
    }
    if not is_hidden:
        subject_dict["predicted_rating"] = player_view.get("predicted_rating")
        subject_dict["impact_pr"] = player_view.get("actual_impact_pr")
        subject_dict["classic_pr"] = player_view.get("actual_classic_pr")

    fact_sheet: dict[str, Any] = {
        "schema_version": FACT_SHEET_SCHEMA_VERSION,
        "data_tier": data_tier,
        "lang": lang,
        "match": {
            "mode": str(match_doc.get("match_group") or "pvp"),
            "map_label": str(match_doc.get("map_display_name") or match_doc.get("map_name") or "")[:48],
            "outcome": str(match_doc.get("outcome") or "unknown"),
            "finish_reason": _finish_reason_label(battle_ctx.get("finish_reason"), lang),
            "duration_sec": duration_sec or None,
            "team_collapse_before_death": team_collapse_before_death if is_standard_pvp else None,
        },
        "subject": {k: v for k, v in subject_dict.items() if v is not None},
        "ship_profile": profile.to_fact_dict(lang),
        "evidence": evidence,
        "verified_tags": verified_tags,
    }

    # Canonical input_revision (excludes volatile rating-model tuning so updates regenerate lazily)
    rev_payload = {
        "data_tier": data_tier,
        "outcome": fact_sheet["match"]["outcome"],
        "finish_reason": fact_sheet["match"]["finish_reason"],
        "ship_id": ship_id,
        "equipped": list(profile.equipped_capabilities),
        "evidence": evidence,
        "verified_tags": verified_tags,
    }
    input_revision = hashlib.sha256(
        json.dumps(rev_payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    ).hexdigest()[:24]

    return fact_sheet, profile, verified_tags, input_revision


def compute_canonical_tags(
    *,
    player_view: dict[str, Any],
    replay_player: dict[str, Any] | None,
    timeline_data: dict[str, Any],
    timeline_flags: dict[str, Any],
    profile: ResolvedShipProfile,
    dd_damage_dealt: int,
    dd_killed: int,
    team_collapse_before_death: bool,
    is_standard_pvp: bool,
    population_baselines: dict[int, dict[str, float]] | None = None,
) -> list[str]:
    """Compute ship-gated, percentile-scaled canonical tags (single source of truth)."""
    tags: list[str] = []
    rating = _safe_float(player_view.get("actual_rating"), 0.0)
    survived = bool(replay_player.get("survived")) if replay_player is not None else bool(player_view.get("actual_survived"))
    max_hp = _safe_int((replay_player or {}).get("max_health"), 0)
    dmg_recv = _safe_int((replay_player or {}).get("damage_received"), 0)
    healed_min = _safe_int((replay_player or {}).get("healed_hp_min"), 0)
    life_sec = _safe_int((replay_player or {}).get("life_time_sec"), 0)
    pot_bd = (replay_player or {}).get("potential_breakdown") or {}
    ribbons = (replay_player or {}).get("ribbons") or {}
    dmg_bd = (replay_player or {}).get("damage_breakdown") or {}
    total_dmg = _safe_int((replay_player or {}).get("damage"), _safe_int(player_view.get("actual_damage"), 0))

    if timeline_flags.get("hp_curve_valid") and timeline_data.get("fatal_burst"):
        tags.append("devstruck")
    elif replay_player and not survived and 0 < life_sec < 240 and max_hp > 0 and dmg_recv >= int(max_hp * 0.85):
        tags.append("early_heavy_damage_death")

    if timeline_flags.get("hp_curve_valid") and (timeline_data.get("sustained_hp_loss") or []):
        tags.append("sustained_pressure")

    if max_hp > 0 and healed_min > 0 and dmg_recv >= int(max_hp * 1.45) and (survived or life_sec >= 720):
        tags.append("attrition_wall")

    if dd_damage_dealt >= 12_000 or dd_killed >= 1:
        tags.append("dd_hunter")

    # Percentile-scaled potential / torpedo dodging
    baseline = (population_baselines or {}).get(profile.ship_id) or {}
    pot_base = _safe_float(baseline.get("potential"), 0.0)
    art_pot = _safe_int(pot_bd.get("artillery"), 0)
    tpd_pot = _safe_int(pot_bd.get("torpedo"), 0)
    art_thresh = int(pot_base * 1.6) if pot_base > 0 else (1_500_000 if profile.ship_type == "Battleship" else 900_000)
    if art_pot >= art_thresh and art_pot > 0:
        tags.append("focus_fire_magnet")
    recv_tpd = _safe_int(((replay_player or {}).get("received_damage_breakdown") or {}).get("torpedo"), 0)
    if tpd_pot >= 250_000 and recv_tpd == 0:
        tags.append("torp_dancer")

    citadels = _safe_int(ribbons.get("citadel"), 0)
    ap_dmg = _safe_int(dmg_bd.get("ap"), 0)
    if "no_ap_shells" not in profile.anti_capabilities and citadels >= 3 and total_dmg > 0 and ap_dmg / total_dmg >= 0.45:
        tags.append("broadside_punisher")

    if is_standard_pvp and team_collapse_before_death:
        tags.append("early_collapse_victim")

    # Role fulfillment check gated on primary_role
    role_hit = (
        (profile.primary_role == "secondary_brawler_bb" and _safe_int(dmg_bd.get("secondary"), 0) >= 25_000)
        or (
            profile.primary_role in ("torpboat_dd", "torpboat_aa_dd")
            and (
                _safe_int((replay_player or {}).get("spotting"), 0) >= 45_000
                or _safe_int(dmg_bd.get("torpedo"), 0) >= 35_000
            )
        )
        or (
            profile.primary_role in ("ap_specialist_cl", "radar_cl", "radar_heavy_ca")
            and (dd_damage_dealt >= 10_000 or citadels >= 3)
        )
    )
    if role_hit:
        tags.append("role_fulfillment")

    if survived and rating >= 6.0:
        tags.append("survivor")

    return list(dict.fromkeys(tags))


def build_deterministic_summary_v2(
    fact_sheet: dict[str, Any],
    profile: ResolvedShipProfile,
) -> dict[str, Any]:
    """Instant, ship-aware, evidence-grounded fallback summary in `zh` or `en`."""
    lang = str(fact_sheet.get("lang") or "zh")
    zh = lang == "zh"
    ship = profile.display_name(lang)
    match_info = fact_sheet.get("match") or {}
    subj = fact_sheet.get("subject") or {}
    outcome = str(match_info.get("outcome") or "unknown")
    rating = _safe_float(subj.get("rating_0_10"), 5.0)
    data_tier = str(fact_sheet.get("data_tier") or "wg_api_exact")
    evidence = fact_sheet.get("evidence") or []

    tone = "positive" if rating >= 6.0 else ("negative" if rating < 4.5 else "neutral")

    if data_tier == "wg_api_diluted":
        return {
            "headline": f"{ship} 多局合并战绩（等待回放补全）" if zh else f"{ship}: multi-battle diluted stats",
            "summary": (
                f"本场 {ship} 的 WG API 数据包含多局合并统计，暂不做单局细节推断；附加本地回放后将自动生成精确战报。"
                if zh
                else f"WG API stats for {ship} reflect multiple merged battles; attach the local replay for an exact single-match breakdown."
            ),
            "claims": [
                {
                    "text": "当前为多局合并数据，需本地回放解锁单局细节。" if zh else "Merged multi-battle API stats; attach replay for exact detail.",
                    "fact_refs": [evidence[0]["id"]] if evidence else [],
                }
            ],
            "tone": "neutral",
        }

    claims: list[dict[str, Any]] = []
    for ev in evidence:
        kind = ev.get("kind")
        eid = ev["id"]
        if kind in ("offense_total", "wg_api_totals"):
            dmg_s = _fmt_k(_safe_int(ev.get("damage"), 0), lang)
            frags = _safe_int(ev.get("frags"), 0)
            claims.append(
                {
                    "text": f"全场打出 {dmg_s} 伤害、{frags} 击杀" if zh else f"Dealt {dmg_s} damage with {frags} frags",
                    "fact_refs": [eid],
                }
            )
        elif kind == "sustained_hp_loss":
            dur_m = max(1, round(_safe_int(ev.get("duration_sec"), 0) / 60.0))
            s_hp = _fmt_k(_safe_int(ev.get("start_hp"), 0), lang)
            e_hp = _fmt_k(_safe_int(ev.get("end_hp"), 0), lang)
            claims.append(
                {
                    "text": f"在 {dur_m} 分钟持续承压中血量从 {s_hp} 降至 {e_hp}" if zh else f"Under sustained pressure for {dur_m}m (HP {s_hp} → {e_hp})",
                    "fact_refs": [eid],
                }
            )
        elif kind == "dot_pressure":
            hp_s = _fmt_k(_safe_int(ev.get("hp_lost"), 0), lang)
            claims.append(
                {
                    "text": f"承受持续起火/进水伤害 {hp_s}" if zh else f"Took {hp_s} continuous fire/flood DoT damage",
                    "fact_refs": [eid],
                }
            )
        elif kind == "sudden_hp_drop" and ev.get("verified_cause"):
            cause = str(ev["verified_cause"])
            hp_s = _fmt_k(_safe_int(ev.get("hp_lost"), 0), lang)
            claims.append(
                {
                    "text": f"遭遇 {cause} 瞬间掉血 {hp_s}" if zh else f"Hit by {cause} for {hp_s} instant HP loss",
                    "fact_refs": [eid],
                }
            )
        elif kind == "tanking_heal" and _safe_int(ev.get("healed_hp_min"), 0) > 0:
            h_s = _fmt_k(_safe_int(ev.get("healed_hp_min"), 0), lang)
            claims.append(
                {
                    "text": f"至少回复血量 {h_s}" if zh else f"Recovered at least {h_s} HP",
                    "fact_refs": [eid],
                }
            )
        if len(claims) >= 3:
            break

    if not claims and evidence:
        claims.append({"text": profile.playstyle(lang), "fact_refs": [evidence[0]["id"]]})

    # Fallback only knows the rating and the result: judge those, never invent a battle story.
    won = outcome == "win"
    lost = outcome == "loss"
    if rating >= 7.5:
        hl = ("这把发挥是真的顶" if won else "打得很顶，结果不给面子" if lost else "这把发挥是真的顶") if zh else (
            "Top-tier game, GG" if won else "Played great, result didn't care" if lost else "Top-tier game"
        )
        jab_zh, jab_en = "这种发挥值得在车队里吹一周。", "Brag about this one all week."
    elif rating >= 6.0:
        hl = ("这把有活，没白开" if won else "打得不赖，可惜没赢" if lost else "这把有活") if zh else (
            "Pulled your weight" if won else "Decent game, wrong result" if lost else "Pulled your weight"
        )
        jab_zh, jab_en = "不错，但离“带飞”还差一口气。", "Good, just not carry-good."
    elif rating >= 4.5:
        hl = ("中规中矩，跟着赢了" if won else "平平无奇的一把" if lost else "平平无奇的一把") if zh else (
            "Along for the ride" if won else "Forgettable, honestly"
        )
        jab_zh, jab_en = "不功不过，下把多带点存在感。", "Fine, not memorable."
    else:
        hl = ("赢了，但别说是你带的" if won else "这把纯纯白给" if lost else "这把属实没开好") if zh else (
            "Won, but not thanks to you" if won else "Free points for the enemy" if lost else "Rough one"
        )
        jab_zh, jab_en = "这把数据不太好看，下把再来。", "Rough numbers — shake it off."

    role_txt = profile.role_label(lang)
    if zh:
        result_zh = "这把赢了" if won else "这把输了" if lost else "这把打完了"
        summary_txt = f"你开{ship}打{role_txt}，{result_zh}。{jab_zh}"
    else:
        result_en = "took the win" if won else "took the loss" if lost else "finished the match"
        summary_txt = f"You took {ship} out as a {role_txt} and {result_en}. {jab_en}"

    return {
        "headline": hl,
        "summary": summary_txt,
        "claims": claims,
        "tone": tone,
    }
