"""Live in-game match radar ingestion (two-stage) and server-side post-game diff resolution."""

from __future__ import annotations

import asyncio
import hashlib
import random
import re
import time
import uuid
from pathlib import Path
from threading import Lock
from typing import Any

from loguru import logger

from wows_bot.clients.wg_api import (
    PRIORITY_POSTGAME,
    PRIORITY_RADAR,
    RADAR_SHIP_FIELDS,
    WGApiClient,
)
from wows_bot.config import Realm
from wows_bot.db.accounts_repo import AccountsRepository
from wows_bot.db.repository import Repository, ShipMeta
from wows_bot.services import econ_items
from wows_bot.services.divisions import division_size
from wows_bot.services.events import EventBus
from wows_bot.services.match_modes import is_ranked, normalize_match_bucket
from wows_bot.services.pr import calculate_pr_aggregate, calculate_pr_single_ship, classify_pr
from wows_bot.services.rating import (
    RANKED_EXPECTATION_RATIOS,
    RATING_V2_MODEL_VERSION,
    compute_match_xp_context,
    compute_weighted_wr,
    is_afk_replay_row,
    predict_player_rating,
    rate_actual_match_v2,
    resolve_ship_expected_raw_xp,
    summarize_teams_and_briefing,
)
from wows_bot.services.replay_results import (
    ReplayConflictError,
    ReplayConstantsStore,
    ReplayResultsError,
    canonical_public_fingerprint,
    merge_results,
    normalize_results,
    parse_build,
    roster_key,
    verify_results_xp_multiplier,
)
from wows_bot.services.stats_builder import extract_mode_bucket, summarize_ship_normalized_pr
from wows_bot.services.win_estimate import estimate_match, player_strength

_BOT_NAME_RE = re.compile(r"^:[^:]+:$")

# Post-game polling cadence (seconds) spanning a ~30-minute match horizon.
# First automatic poll waits 180s (3 min) so WG /ships/stats/ lag from players' previous matches
# isn't misattributed mid-battle; battle-end watcher & manual button trigger immediately via /finalize.
POSTGAME_POLL_DELAYS: tuple[int, ...] = (180, 60, 60, 75, 75, 75, 75, 75, 75, 75, 75, 75, 75, 75, 90, 90, 90, 90, 90, 90, 90)
POSTGAME_HORIZON_SECONDS = 1860  # 31 minutes max from match start
REPLAY_MATCH_TIME_WINDOW_SECONDS = 20 * 60  # ±20 minutes for sibling/fallback replay matching
TEAMMATE_REPLAY_WAIT_WINDOW_SECONDS = 45 * 60  # Max 45 min after match start to wait for a teammate replay

# Stage-2 per-player retry backoff for transient WG /ships/stats/ failures (e.g. 504 SOURCE_NOT_AVAILABLE).
# Exponential base 2s (2, 4, 8, 16, 32, 64s...) with 0.8-1.2x jitter, capped at ~3.5 minutes
# so pre-match snapshots are captured before the battle ends.
STAGE2_RETRY_BASE_DELAY = 2.0
STAGE2_RETRY_MAX_DELAY = 64.0
STAGE2_RETRY_MAX_CUMULATIVE_SECONDS = 210.0
STAGE2_RETRY_JITTER_RANGE: tuple[float, float] = (0.8, 1.2)
STAGE2_RETRY_DEBOUNCE_SECONDS = 1.5

_STAGE2_PREMATCH_FIELDS: tuple[str, ...] = (
    "account_id",
    "clan_tag",
    "is_guildmate",
    "hidden_profile",
    "last_battle_time",
    "last_battle_days",
    "account_battles",
    "account_wr",
    "pre_account_battles",
    "stats_status",
    "stats_retry_at",
    "account_pr",
    "account_ship_norm_pr",
    "ship_battles",
    "ship_wr",
    "ship_avg_damage",
    "ship_pr",
    "ranked_battles",
    "ranked_wr",
    "ranked_ship_battles",
    "ranked_ship_wr",
    "ranked_ship_avg_damage",
    "pre_ship_snapshot",
    "weighted_wr",
    "predicted_rating",
    "predicted_tier",
    "predicted_color",
    "predicted_confidence",
    "predicted_breakdown",
)

_ACTUAL_RATING_FIELDS = {
    "actual_pr": "actual_classic_pr",
    "actual_classic_pr": "actual_classic_pr",
    "actual_impact_pr": "actual_impact_pr",
    "actual_rating": "actual_rating",
    "actual_tier": "tier_key",
    "actual_tier_key": "tier_key",
    "actual_color": "color",
    "rating_delta": "delta",
    "performance_tag": "performance_tag",
    "actual_confidence": "confidence",
    "signal_tier": "signal_tier",
    "expected_source": "expected_source",
    "actual_breakdown": "breakdown",
}

_WG_POSTGAME_FIELDS: tuple[str, ...] = (
    "hidden_profile",
    "predicted_rating",
    "predicted_tier",
    "predicted_confidence",
    "post_status",
    "actual_battles_delta",
    "actual_damage",
    "actual_frags",
    "actual_xp",
    "actual_spotting",
    "actual_potential",
    "actual_planes",
    "actual_survived",
    "actual_win",
    "post_source",
    "actual_base_xp",
    "actual_raw_xp",
    *_ACTUAL_RATING_FIELDS,
)


class MatchNotFoundError(Exception):
    """Raised when a requested live match does not exist for the owner."""


def _player_match_key(p: dict[str, Any]) -> tuple[str, str, int]:
    return (
        str(p.get("team") or ""),
        str(p.get("nickname") or "").lower(),
        int(p.get("ship_id") or 0),
    )


_REPLAY_COVERAGE_KEYS: tuple[str, ...] = (
    "battle_duration_sec",
    "replay_arena_unique_id",
    "replay_attached_at",
    "replay_source",
    "replay_fingerprint",
    "replay_player_count",
)

_LOCAL_REPLAY_UNAVAILABLE_KEYS: tuple[str, ...] = (
    "local_replay_unavailable",
    "local_replay_unavailable_reason",
    "local_replay_file_name",
)

_PENDING_TEAMMATE_KEYS: tuple[str, ...] = (
    "pending_teammate_replays",
    "pending_teammate_count",
    "teammate_wait_until",
)


def _has_self_earnings(match_doc: dict[str, Any]) -> bool:
    self_p = next((p for p in (match_doc.get("players") or []) if p.get("is_self")), None)
    if self_p is None:
        return False
    return self_p.get("earned_credits") is not None or self_p.get("earned_xp") is not None


def _preserve_replay_coverage(
    new_cov: dict[str, Any], old_cov: dict[str, Any] | None
) -> dict[str, Any]:
    if not old_cov:
        return new_cov
    if old_cov.get("result_source") == "replay":
        merged = {**new_cov, "result_source": "replay"}
        for key in _REPLAY_COVERAGE_KEYS:
            if key in old_cov:
                merged[key] = old_cov[key]
        if "match_context" in old_cov:
            merged["match_context"] = old_cov["match_context"]
        if old_cov.get("local_replay_unavailable"):
            for key in _LOCAL_REPLAY_UNAVAILABLE_KEYS:
                if key in old_cov:
                    merged[key] = old_cov[key]
        else:
            for key in _LOCAL_REPLAY_UNAVAILABLE_KEYS:
                merged.pop(key, None)
        for key in _PENDING_TEAMMATE_KEYS:
            merged.pop(key, None)
        return merged
    if new_cov.get("result_source") == "replay":
        merged = {**new_cov}
        for key in _PENDING_TEAMMATE_KEYS:
            merged.pop(key, None)
        return merged
    # Preserve concluded local-replay-unavailable markers across Stage-1/Stage-2/post-game saves.
    if old_cov.get("local_replay_unavailable"):
        merged = {**new_cov}
        for key in _LOCAL_REPLAY_UNAVAILABLE_KEYS:
            if key in old_cov:
                merged[key] = old_cov[key]
        return merged
    return new_cov


def _confirmed_unplayed(ship_entry: dict[str, Any] | None) -> bool:
    """True when a loaded ship list shows no battles in this ship (not when the random count is missing).

    Ranked battles count too; they are only loaded for ranked matches.
    """
    if ship_entry is None:
        return True
    pvp = ship_entry.get("pvp")
    return (
        isinstance(pvp, dict)
        and pvp.get("battles") == 0
        and extract_mode_bucket(ship_entry, "rank_solo")["battles"] == 0
    )


_RANKED_FIELDS: tuple[str, ...] = (
    "ranked_battles", "ranked_wr", "ranked_ship_battles", "ranked_ship_wr", "ranked_ship_avg_damage",
)
_RANKED_COUNTERS: tuple[str, ...] = (
    "battles", "wins", "survived_battles", "damage_dealt", "frags", "xp", "damage_scouting", "art_agro",
    "torpedo_agro", "planes_killed",
)


def _ranked_loaded(ships: list[dict[str, Any]]) -> bool:
    """Whether the ranked statistics came with this ship list at all."""
    return any(isinstance(e.get("rank_solo"), dict) for e in ships)


def _ranked_bucket(ship_entry: dict[str, Any]) -> dict[str, int] | None:
    """Ranked counters of one ship; None when some are missing, which must not read as zero wins or damage.

    No bucket at all, or an explicit zero, means the ship was never taken into ranked.
    """
    raw = ship_entry.get("rank_solo") or {}
    if raw and raw.get("battles") != 0 and any(raw.get(k) is None for k in _RANKED_COUNTERS):
        return None
    return extract_mode_bucket(ship_entry, "rank_solo")


def _ranked_record(ships: list[dict[str, Any]], ship_id: int) -> dict[str, Any]:
    """A player's ranked record over all seasons, overall and in the ship of this match; None = unknown."""
    if not _ranked_loaded(ships):
        return dict.fromkeys(_RANKED_FIELDS)
    buckets = {int(e.get("ship_id") or 0): _ranked_bucket(e) for e in ships}
    known = [b for b in buckets.values() if b is not None]
    battles = sum(b["battles"] for b in known)
    ship = buckets.get(ship_id, {"battles": 0})
    n = ship["battles"] if ship else 0
    return {
        "ranked_battles": battles if len(known) == len(buckets) or battles else None,
        "ranked_wr": round(100.0 * sum(b["wins"] for b in known) / battles, 2) if battles else None,
        "ranked_ship_battles": ship["battles"] if ship else None,
        "ranked_ship_wr": round(100.0 * ship["wins"] / n, 2) if ship and n else None,
        "ranked_ship_avg_damage": round(ship["damage_dealt"] / n) if ship and n else None,
    }


def _with_ranked(random: dict[str, int], ranked: dict[str, int], ship_type: str) -> dict[str, Any]:
    """Random and ranked battles in one ship, the ranked ones brought to what they would be in random."""
    damage, frags, spotting, potential, _ = RANKED_EXPECTATION_RATIOS.get(ship_type, (1.0,) * 5)
    ratios = {
        "damage_dealt": damage, "frags": frags, "damage_scouting": spotting,
        "art_agro": potential, "torpedo_agro": potential,
    }
    return {k: v + ranked.get(k, 0) / ratios.get(k, 1.0) for k, v in random.items()}


def _ship_averages(bucket: dict[str, Any]) -> dict[str, Any]:
    n = bucket["battles"]
    return {
        "battles": int(n),
        "win_rate": round((bucket["wins"] / n) * 100.0, 2),
        "avg_damage": int(round(bucket["damage_dealt"] / n)),
        "avg_frags": bucket["frags"] / n,
        "avg_spotting": bucket["damage_scouting"] / n,
        "avg_potential": (bucket["art_agro"] + bucket["torpedo_agro"]) / n,
        "avg_planes": bucket["planes_killed"] / n,
    }


def _has_any_result(match_doc: dict[str, Any], players: list[dict[str, Any]]) -> bool:
    return (
        match_doc.get("status") in ("completed", "partial")
        or match_doc.get("outcome") in ("win", "loss", "draw")
        or (match_doc.get("coverage") or {}).get("result_source") == "replay"
        or any(p.get("post_source") for p in players)
    )


def _rounded_strength(player: dict[str, Any]) -> float | None:
    strength = player_strength(player)
    return None if strength is None else round(strength, 4)


def _build_match_summary(
    match_doc: dict[str, Any], players: list[dict[str, Any]], *, lang: str, finished: bool = False
) -> dict[str, Any]:
    """Team summary plus the pre-match win estimate.

    Once a battle has any result, the stored estimate is kept as it was, even if it is preliminary
    or None: results and later profile changes must not rewrite the forecast. Player strengths are
    stored and frozen with it.
    """
    summary = summarize_teams_and_briefing(players, lang=lang)
    previous = match_doc.get("summary") or {}
    finished = finished or _has_any_result(match_doc, players)
    if finished and "win_estimate" in previous:
        summary["win_estimate"] = previous["win_estimate"]
    else:
        # Kept with the forecast it belongs to: the live view and the curve must start from the same numbers.
        for p in players:
            p["strength"] = _rounded_strength(p)
        summary["win_estimate"] = estimate_match(players, match_group=str(match_doc.get("match_group") or ""))
    return summary


def match_summary_for_client(match_doc: dict[str, Any]) -> dict[str, Any]:
    """Stored summary, with the win estimate filled in for matches saved before it existed."""
    summary = dict(match_doc.get("summary") or {})
    if "win_estimate" not in summary:
        summary["win_estimate"] = estimate_match(
            match_doc.get("players") or [], match_group=str(match_doc.get("match_group") or "")
        )
    return summary


def _is_bot_name(name: str) -> bool:
    return bool(_BOT_NAME_RE.match(name.strip()))


_SELF_ONLY_EARNING_KEYS: tuple[str, ...] = ("earned_breakdown", "earned_free_xp")


def roster_has_carriers(ship_types: list[str | None]) -> bool | None:
    """True if any carrier is known; False only when every class is known; else None (reward-only AA)."""
    if any(t == "AirCarrier" for t in ship_types):
        return True
    if not ship_types or any(not t for t in ship_types):
        return None
    return False


def serialize_player_for_client(p: dict[str, Any]) -> dict[str, Any]:
    """Strip internal pre-match snapshot state and opponent-only earnings before sending to clients.

    Detailed economics (`earned_breakdown`, `earned_free_xp`) are only ever sent for the owner's own row.
    """
    is_enemy = p.get("team") != "friendly"
    is_self = bool(p.get("is_self"))
    out = {
        k: v
        for k, v in p.items()
        if k != "pre_ship_snapshot"
        and not (is_enemy and k in ("earned_xp", "earned_credits"))
        and not ((is_enemy or not is_self) and k in _SELF_ONLY_EARNING_KEYS)
        and not (p.get("hidden_profile") and k in _RANKED_FIELDS)
    }
    if p.get("hidden_profile"):
        # Found out after the stats had loaded: what was worked out from them stays on the server.
        out["strength"] = None
        out["predicted_breakdown"] = {}
    elif "strength" not in out:  # saved before strengths were kept
        out["strength"] = _rounded_strength(p)
    bd = out.get("earned_breakdown")
    if isinstance(bd, dict):
        sources = [
            str(item.get("source"))
            for section in ("credits", "xp", "free_xp")
            for item in ((bd.get(section) or {}).get("bonuses") or [])
            if isinstance(item, dict)
        ]
        names = econ_items.names_for(sources)
        if names:
            out["earned_source_names"] = names
    return out


def serialize_match_for_client(match_doc: dict[str, Any]) -> dict[str, Any]:
    """Consistent public serializer used by REST endpoints and WebSocket events."""
    cov = dict(match_doc.get("coverage") or {})
    raw_arena = cov.get("replay_arena_unique_id")
    if isinstance(raw_arena, int) and not isinstance(raw_arena, bool) and raw_arena > 0:
        cov["replay_arena_unique_id"] = str(raw_arena)
    return {
        **match_doc,
        "coverage": cov,
        "summary": match_summary_for_client(match_doc),
        "players": [serialize_player_for_client(p) for p in match_doc.get("players") or []],
    }


def match_roster_key(match_doc: dict[str, Any]) -> str:
    return roster_key(
        str(match_doc.get("realm") or ""),
        [(str(p.get("nickname") or ""), int(p.get("ship_id") or 0)) for p in match_doc.get("players") or []],
    )


def _allowed_uploader_team_ids(
    results: dict[str, Any], *, uploader_account_db_id: int | None = None
) -> set[int]:
    """Return replay `team_id`s of verified uploader(s) for `results`."""
    if uploader_account_db_id is not None:
        uploader_ids = {int(uploader_account_db_id)}
    else:
        raw_ids = results.get("uploader_account_db_ids")
        if isinstance(raw_ids, list) and raw_ids:
            uploader_ids = {int(x) for x in raw_ids}
        elif results.get("uploader_account_db_id") is not None:
            uploader_ids = {int(results["uploader_account_db_id"])}
        else:
            uploader_ids = set()
    return {
        int(r["team_id"])
        for r in results.get("players") or []
        if int(r["account_db_id"]) in uploader_ids
    }


def _owner_replay_team_ids(
    results: dict[str, Any], owner_exclusive_account_ids: set[int] | None
) -> set[int]:
    """Return replay `team_id`s of WG accounts exclusively bound to a match doc's owner."""
    if not owner_exclusive_account_ids:
        return set()
    return {
        int(r["team_id"])
        for r in results.get("players") or []
        if int(r["account_db_id"]) in owner_exclusive_account_ids
    }


def _build_correlation_keys(
    *,
    owner_account_id: str,
    realm: Realm,
    map_name: str,
    match_group: str,
    started_at: int,
    vehicles: list[dict[str, Any]],
) -> tuple[str, str]:
    rounded_ts = int(started_at // 300) * 300
    roster_sig = "|".join(
        sorted(f"{str(v.get('name', '')).strip().lower()}:{int(v.get('ship_id') or v.get('shipId') or 0)}" for v in vehicles)
    )
    corr_raw = f"{realm}:{map_name.strip().lower()}:{match_group.strip().lower()}:{rounded_ts}:{roster_sig}"
    corr_key = hashlib.sha256(corr_raw.encode("utf-8")).hexdigest()[:32]
    idem_raw = f"{owner_account_id}:{corr_key}"
    idem_key = hashlib.sha256(idem_raw.encode("utf-8")).hexdigest()[:32]
    return idem_key, corr_key


def _apply_account_info(
    p: dict[str, Any],
    info: dict[str, Any],
    *,
    now: int,
    unsupported_mode: bool,
) -> None:
    """Hydrate Stage-1 account-level fields from a WG `/account/info/` payload."""
    hidden = bool(info.get("hidden_profile"))
    p["hidden_profile"] = hidden
    if hidden:
        p["last_battle_time"] = 0
        p["last_battle_days"] = None
        p["account_battles"] = None
        p["account_wr"] = None
        p["weighted_wr"] = None
        p["pre_account_battles"] = 0
        p["predicted_rating"] = None
        p["predicted_tier"] = "hidden"
        p["predicted_color"] = "#64748b"
        p["predicted_confidence"] = "hidden"
        p["predicted_breakdown"] = {}
        for field in _RANKED_FIELDS:
            p.pop(field, None)
        p["stats_status"] = "ok"
        p["stats_retry_at"] = None
        if not p.get("post_source") and p.get("post_status") in ("pending", "unresolved", None):
            p["post_status"] = "unsupported_mode" if unsupported_mode else "hidden"
        return

    pvp_overall = (info.get("statistics") or {}).get("pvp") or {}
    acct_battles = int(pvp_overall.get("battles") or 0)
    acct_wins = int(pvp_overall.get("wins") or 0)
    acct_wr = round((acct_wins / acct_battles) * 100.0, 2) if acct_battles > 0 else None
    last_bt = int(info.get("last_battle_time") or 0)
    last_bt_days = max(0, int((now - last_bt) // 86400)) if last_bt > 0 else None

    p["last_battle_time"] = last_bt
    p["last_battle_days"] = last_bt_days
    p["account_battles"] = acct_battles
    p["account_wr"] = acct_wr
    if p.get("weighted_wr") is None:
        p["weighted_wr"] = acct_wr
    p["pre_account_battles"] = acct_battles


def _mark_player_unavailable(p: dict[str, Any], *, unsupported_mode: bool) -> None:
    """Mark a player's stats as unavailable without falsely labeling them as hidden_profile."""
    p["stats_status"] = "unavailable"
    p["stats_retry_at"] = None
    if p.get("predicted_rating") is None and not p.get("hidden_profile"):
        p["predicted_tier"] = "unavailable"
        p["predicted_confidence"] = "none"
    if (
        not unsupported_mode
        and not p.get("post_source")
        and p.get("post_status") == "pending"
        and (not p.get("account_id") or p.get("pre_ship_snapshot") is None)
    ):
        p["post_status"] = "unresolved"


def _finalize_retrying_players_if_terminal(match_doc: dict[str, Any]) -> bool:
    """Clear any leftover 'retrying' stats badges once a match has reached a terminal state."""
    if match_doc.get("status") not in ("completed", "partial"):
        return False
    changed = False
    for p in match_doc.get("players") or []:
        if p.get("stats_status") == "retrying":
            p["stats_status"] = "unavailable"
            p["stats_retry_at"] = None
            changed = True
    return changed


def _relation_to_team(relation: int) -> tuple[str, bool]:
    # Verified WoWS tempArenaInfo.json convention: 0 = self, 1 = ally, 2 = enemy
    if relation == 0:
        return "friendly", True
    if relation == 1:
        return "friendly", False
    return "enemy", False


def _compute_coverage(players: list[dict[str, Any]], *, unsupported_mode: bool = False) -> dict[str, Any]:
    humans = [p for p in players if not p.get("is_bot")]
    total_humans = len(humans)
    if unsupported_mode:
        return {
            "total_humans": total_humans,
            "exact_count": 0,
            "diluted_count": 0,
            "hidden_count": sum(1 for p in humans if p.get("hidden_profile")),
            "pending_count": 0,
            "unresolved_count": 0,
            "unsupported_mode": True,
            "coverage_pct": 0.0,
        }
    exact_cnt = sum(1 for p in humans if p.get("post_status") == "exact")
    diluted_cnt = sum(1 for p in humans if p.get("post_status") == "diluted")
    pending_cnt = sum(1 for p in humans if p.get("post_status") == "pending")
    unresolved_cnt = sum(1 for p in humans if p.get("post_status") == "unresolved")
    hidden_cnt = sum(
        1
        for p in humans
        if p.get("post_status") == "hidden"
        or (
            p.get("hidden_profile")
            and p.get("post_status") not in ("exact", "diluted", "pending", "unresolved")
        )
    )
    return {
        "total_humans": total_humans,
        "exact_count": exact_cnt,
        "diluted_count": diluted_cnt,
        "hidden_count": hidden_cnt,
        "pending_count": pending_cnt,
        "unresolved_count": unresolved_cnt,
        "unsupported_mode": False,
        "coverage_pct": round((exact_cnt / total_humans) * 100.0, 1) if total_humans > 0 else 0.0,
    }


def _apply_highlights(players: list[dict[str, Any]], self_clan_tag: str | None) -> None:
    """Populate non-clashing player highlight tags (`self`, `guildmate`, `clanmate`, `hidden`,
    `carry_threat`, `weak_link`, `mvp`, `overperformer`, `underperformer`).
    """
    # Identify team MVPs strictly among `exact` post-game rows
    mvp_ids: set[str] = set()
    for team in ("friendly", "enemy"):
        exact_rows = [
            p
            for p in players
            if p.get("team") == team
            and p.get("post_status") == "exact"
            and p.get("actual_rating") is not None
        ]
        if exact_rows:
            best = max(exact_rows, key=lambda p: (float(p["actual_rating"]), int(p.get("actual_damage") or 0)))
            mvp_ids.add(f"{team}:{best.get('nickname', '')}")

    for p in players:
        tags: list[str] = []
        if p.get("is_self"):
            tags.append("self")
        if p.get("is_bot"):
            tags.append("bot")
        if p.get("is_guildmate"):
            tags.append("guildmate")
        if (
            self_clan_tag
            and p.get("clan_tag")
            and str(p["clan_tag"]).upper() == self_clan_tag.upper()
            and not p.get("is_self")
        ):
            tags.append("clanmate")
        if p.get("hidden_profile"):
            tags.append("hidden")
        elif p.get("predicted_rating") is not None:
            pr_score = float(p["predicted_rating"])
            if pr_score >= 7.0:
                tags.append("carry_threat")
            elif pr_score <= 3.5:
                tags.append("weak_link")

        if f"{p.get('team')}:{p.get('nickname', '')}" in mvp_ids:
            tags.append("mvp")
        perf_tag = p.get("performance_tag")
        if perf_tag in ("overperformer", "underperformer"):
            tags.append(perf_tag)

        p["highlight_tags"] = tags


class _MatchRetryCoordinator:
    """Coalesces asynchronous per-player Stage-2 retry updates into debounced DB merges + WS publishes."""

    def __init__(
        self,
        service: RadarService,
        *,
        match_id: str,
        owner_account_id: str,
        lang: str,
        unsupported_mode: bool,
        generation: int,
        active_count: int,
    ) -> None:
        self._service = service
        self.match_id = match_id
        self.owner_account_id = owner_account_id
        self.lang = lang
        self.unsupported_mode = unsupported_mode
        self.generation = generation
        self._active_count = active_count
        self._pending_merge: dict[tuple[str, str, int], dict[str, Any]] = {}
        self._pending_pop_samples: list[dict[str, float | int]] = []
        self._timer_task: asyncio.Task[None] | None = None
        self._flush_lock = asyncio.Lock()

    def record_update(
        self,
        player: dict[str, Any],
        pop_samples: list[dict[str, float | int]],
    ) -> None:
        self._pending_merge[_player_match_key(player)] = dict(player)
        if pop_samples:
            self._pending_pop_samples.extend(pop_samples)
        self._schedule_flush()

    def _schedule_flush(self) -> None:
        if self._active_count <= 1:
            # Final task will flush immediately in task_finished()
            return
        if self._timer_task is not None and not self._timer_task.done():
            return
        task = asyncio.create_task(
            self._debounced_flush(),
            name=f"radar-retry-flush-{self.match_id[:8]}",
        )
        self._timer_task = task
        self._service._track_bg_task(task)

    async def _debounced_flush(self) -> None:
        try:
            await self._service._sleep(STAGE2_RETRY_DEBOUNCE_SECONDS)
        except asyncio.CancelledError:
            return
        self._timer_task = None
        await self.flush()

    async def flush(self) -> None:
        async with self._flush_lock:
            if self._service._retry_generations.get(self.match_id) != self.generation:
                self._pending_merge.clear()
                self._pending_pop_samples.clear()
                return
            if not self._pending_merge and not self._pending_pop_samples:
                return
            batch = list(self._pending_merge.values())
            self._pending_merge.clear()
            samples = list(self._pending_pop_samples)
            self._pending_pop_samples.clear()

            if samples:
                await asyncio.to_thread(self._service.accounts.record_ship_population_samples, samples)

            if not batch:
                return

            saved_doc = await asyncio.to_thread(
                self._service._merge_stage2_and_save,
                self.match_id,
                batch,
                lang=self.lang,
                unsupported_mode=self.unsupported_mode,
                skip_if_terminal=True,
            )
            if saved_doc is not None:
                if (saved_doc.get("coverage") or {}).get("local_replay_unavailable") and (
                    saved_doc.get("coverage") or {}
                ).get("result_source") != "replay":
                    await asyncio.to_thread(self._service.hydrate_teammate_replay_status, [saved_doc])
                self._service.events.publish_to_account(
                    self.owner_account_id,
                    {"type": "radar.completed", "match": serialize_match_for_client(saved_doc)},
                )

    async def task_finished(self) -> None:
        self._active_count -= 1
        if self._active_count <= 0:
            timer = self._timer_task
            self._timer_task = None
            if timer is not None and not timer.done():
                timer.cancel()
            await self.flush()
            if self._service._retry_generations.get(self.match_id) == self.generation:
                self._service._retry_generations.pop(self.match_id, None)

    def task_cancelled(self) -> None:
        self._active_count -= 1
        if self._active_count <= 0:
            timer = self._timer_task
            self._timer_task = None
            if timer is not None and not timer.done():
                timer.cancel()
            if self._service._retry_generations.get(self.match_id) == self.generation:
                self._service._retry_generations.pop(self.match_id, None)


class RadarService:
    """Two-stage live match radar + durable server-side post-game diff resolution."""

    def __init__(
        self,
        repo: Repository,
        accounts_repo: AccountsRepository,
        wg: WGApiClient,
        events: EventBus,
        *,
        default_guild_id: str | None = None,
        constants_cache_dir: Path | None = None,
        enable_vortex_xp_sampling: bool = False,
    ) -> None:
        self.repo = repo
        self.replay_constants = ReplayConstantsStore(constants_cache_dir or Path("/tmp/wows_constants"))
        self.accounts = accounts_repo
        self.wg = wg
        self.events = events
        self.default_guild_id = default_guild_id
        self.enable_vortex_xp_sampling = enable_vortex_xp_sampling
        self._replay_score_lock = Lock()
        self._active_user_ingests: set[str] = set()
        self._bg_tasks: set[asyncio.Task[None]] = set()
        self._retry_generations: dict[str, int] = {}

    def _track_bg_task(self, task: asyncio.Task[None]) -> None:
        self._bg_tasks.add(task)
        task.add_done_callback(self._bg_tasks.discard)

    def _compute_retry_delay(self, retry_idx: int) -> float:
        base = min(STAGE2_RETRY_MAX_DELAY, STAGE2_RETRY_BASE_DELAY * (2**retry_idx))
        lo, hi = STAGE2_RETRY_JITTER_RANGE
        return base * random.uniform(lo, hi)

    async def _sleep(self, seconds: float) -> None:
        await asyncio.sleep(seconds)

    async def _is_match_stopped(self, match_id: str, generation: int) -> bool:
        if self._retry_generations.get(match_id) != generation:
            return True
        latest = await asyncio.to_thread(self.accounts.get_live_match_internal, match_id)
        if latest is None:
            return True
        return latest.get("status") in ("completed", "partial")

    async def ingest_live_match(
        self,
        *,
        owner_account_id: str,
        realm: Realm,
        map_name: str,
        map_display_name: str,
        match_group: str,
        game_logic: str,
        started_at: int,
        vehicles: list[dict[str, Any]],
        lang: str = "zh",
        force_refresh: bool = False,
        skip_postgame: bool = False,
    ) -> dict[str, Any]:
        """Stage 1 synchronous fast ingest (<1s) + launches Stage 2 progressive resolution."""
        idem_key, corr_key = _build_correlation_keys(
            owner_account_id=owner_account_id,
            realm=realm,
            map_name=map_name,
            match_group=match_group,
            started_at=started_at,
            vehicles=vehicles,
        )

        existing = self.accounts.get_live_match_by_idempotency(owner_account_id, idem_key)
        if existing is not None:
            is_protected = (
                not force_refresh
                or _has_any_result(existing, existing.get("players") or [])
            )
            if is_protected:
                if (existing.get("coverage") or {}).get("local_replay_unavailable") and (
                    existing.get("coverage") or {}
                ).get("result_source") != "replay":
                    await asyncio.to_thread(self.hydrate_teammate_replay_status, [existing])
                return serialize_match_for_client(existing)

        if owner_account_id in self._active_user_ingests:
            raise RuntimeError("radar_ingest_already_in_progress")

        self._active_user_ingests.add(owner_account_id)
        handed_off = False
        try:
            doc, handed_off = await self._ingest_stage1(
                owner_account_id=owner_account_id,
                existing_match_id=existing["id"] if existing is not None else None,
                idem_key=idem_key,
                corr_key=corr_key,
                realm=realm,
                map_name=map_name,
                map_display_name=map_display_name,
                match_group=match_group,
                game_logic=game_logic,
                started_at=started_at,
                vehicles=vehicles,
                lang=lang,
                force_refresh=force_refresh,
                skip_postgame=skip_postgame,
            )
            return serialize_match_for_client(doc)
        finally:
            if not handed_off:
                self._active_user_ingests.discard(owner_account_id)

    async def _relay_external_stage2(
        self,
        match_id: str,
        owner_account_id: str,
        *,
        initial_updated_at: int,
    ) -> None:
        """Relay Stage-2 completion from a peer replica (e.g. prod/staging sharing SQLite) to local WS."""
        for _ in range(16):
            await self._sleep(1.5)
            latest = await asyncio.to_thread(self.accounts.get_live_match_internal, match_id)
            if latest is None:
                return
            updated_at = int(latest.get("updated_at") or 0)
            still_pending = any(
                not p.get("is_bot") and not p.get("hidden_profile") and p.get("predicted_tier") == "pending"
                for p in (latest.get("players") or [])
            )
            if updated_at > initial_updated_at or not still_pending or latest.get("status") != "live":
                if (latest.get("coverage") or {}).get("local_replay_unavailable") and (
                    latest.get("coverage") or {}
                ).get("result_source") != "replay":
                    await asyncio.to_thread(self.hydrate_teammate_replay_status, [latest])
                self.events.publish_to_account(
                    owner_account_id,
                    {"type": "radar.completed", "match": serialize_match_for_client(latest)},
                )
                return

    async def _ingest_stage1(
        self,
        *,
        owner_account_id: str,
        existing_match_id: str | None,
        idem_key: str,
        corr_key: str,
        realm: Realm,
        map_name: str,
        map_display_name: str,
        match_group: str,
        game_logic: str,
        started_at: int,
        vehicles: list[dict[str, Any]],
        lang: str,
        force_refresh: bool = False,
        skip_postgame: bool = False,
    ) -> tuple[dict[str, Any], bool]:
        now = int(time.time())
        stats_bucket, _ = normalize_match_bucket(match_group)
        unsupported_mode = stats_bucket is None or skip_postgame

        ship_ids = [int(v.get("ship_id") or v.get("shipId") or 0) for v in vehicles]
        ships_meta = self.repo.get_ships_map([s for s in ship_ids if s > 0])
        guildmate_aids = self.accounts.get_verified_guildmate_account_ids(
            realm, default_guild_id=self.default_guild_id
        )

        human_names = [
            str(v.get("name") or "").strip()
            for v in vehicles
            if str(v.get("name") or "").strip() and not _is_bot_name(str(v.get("name") or ""))
        ]

        # Stage 1A: Exact nickname -> account_id (cache + 1 batch WG call)
        cached_names = self.accounts.get_cached_names(realm, human_names)
        missing_names = [n for n in human_names if n.lower() not in cached_names]
        resolved_names: dict[str, tuple[int, str]] = dict(cached_names)
        name_batch_failed = False
        if missing_names and self.wg.application_id:
            try:
                exact_batch = await self.wg.search_accounts_exact_batch(
                    realm, missing_names, priority=PRIORITY_RADAR
                )
                new_cache: list[tuple[int, str]] = []
                for low, entry in exact_batch.items():
                    aid = int(entry["account_id"])
                    rn = str(entry["nickname"])
                    resolved_names[low] = (aid, rn)
                    new_cache.append((aid, rn))
                if new_cache:
                    try:
                        await asyncio.to_thread(self.accounts.upsert_cached_names, realm, new_cache)
                    except Exception as cache_exc:
                        logger.warning("Radar name cache upsert failed on {}: {}", realm, cache_exc)
            except Exception as exc:
                name_batch_failed = True
                logger.warning("Radar batch name resolution failed on {}: {}", realm, exc)

        # Stage 1B: 1 batch /account/info/ + 1 batch /clans/accountinfo/ (independent failure isolation)
        aids = list({aid for aid, _ in resolved_names.values()})
        acc_info_map: dict[int, dict[str, Any]] = {}
        clan_map: dict[int, dict[str, Any] | None] = {}
        info_batch_failed = False
        clan_batch_failed = False
        if aids and self.wg.application_id:
            info_res, clan_res = await asyncio.gather(
                self.wg.get_accounts_info_batch(realm, aids, priority=PRIORITY_RADAR),
                self.wg.get_accounts_clan_batch(realm, aids, priority=PRIORITY_RADAR),
                return_exceptions=True,
            )
            if isinstance(info_res, BaseException):
                info_batch_failed = True
                logger.warning("Radar stage-1 batch /account/info failed on {}: {}", realm, info_res)
            else:
                acc_info_map = info_res
            if isinstance(clan_res, BaseException):
                clan_batch_failed = True
                logger.warning("Radar stage-1 batch /clans/accountinfo failed on {}: {}", realm, clan_res)
            else:
                clan_map = clan_res

        players: list[dict[str, Any]] = []
        for v in vehicles:
            raw_name = str(v.get("name") or "").strip()
            sid = int(v.get("ship_id") or v.get("shipId") or 0)
            relation = int(v.get("relation") if v.get("relation") is not None else 2)
            team, is_self = _relation_to_team(relation)
            meta: ShipMeta | None = ships_meta.get(sid)
            is_bot = _is_bot_name(raw_name)

            aid_tuple = None if is_bot else resolved_names.get(raw_name.lower())
            aid = aid_tuple[0] if aid_tuple else None
            canonical_nick = aid_tuple[1] if aid_tuple else raw_name

            info = acc_info_map.get(aid) if aid is not None else None
            clan = clan_map.get(aid) if aid is not None else None
            # Only trust explicit WG hidden_profile=True; never treat a failed/missing lookup as hidden.
            hidden = bool(info.get("hidden_profile")) if info is not None else False
            name_not_found = (
                not is_bot
                and aid is None
                and not name_batch_failed
                and bool(self.wg.application_id)
            )
            info_not_found = (
                not is_bot
                and aid is not None
                and info is None
                and not info_batch_failed
                and bool(self.wg.application_id)
            )
            lookup_not_found = name_not_found or info_not_found
            name_needs_retry = not is_bot and aid is None and name_batch_failed

            pvp_overall = ((info or {}).get("statistics") or {}).get("pvp") or {}
            acct_battles = int(pvp_overall.get("battles") or 0) if info is not None else None
            acct_wins = int(pvp_overall.get("wins") or 0) if info is not None else 0
            acct_wr = (
                round((acct_wins / acct_battles) * 100.0, 2)
                if (acct_battles is not None and acct_battles > 0)
                else None
            )

            last_bt = int((info or {}).get("last_battle_time") or 0)
            last_bt_days = max(0, int((now - last_bt) // 86400)) if (last_bt > 0 and not hidden) else None

            if hidden:
                pred_tier = "hidden"
                pred_conf = "hidden"
                init_stats_status: str | None = None
            elif lookup_not_found:
                pred_tier = "unavailable"
                pred_conf = "none"
                init_stats_status = "unavailable"
            elif name_needs_retry:
                pred_tier = "pending"
                pred_conf = "pending"
                init_stats_status = "retrying"
            else:
                pred_tier = "pending"
                pred_conf = "pending"
                init_stats_status = None

            if is_bot:
                init_post_status = "bot"
            elif unsupported_mode:
                init_post_status = "unsupported_mode"
            elif hidden:
                init_post_status = "hidden"
            elif lookup_not_found:
                init_post_status = "unresolved"
            else:
                init_post_status = "pending"

            players.append(
                {
                    "team": team,
                    "relation": relation,
                    "is_self": is_self,
                    "is_bot": is_bot,
                    "is_guildmate": bool(aid is not None and aid in guildmate_aids),
                    "account_id": aid,
                    "nickname": canonical_nick,
                    "clan_tag": str(clan["tag"]) if clan and clan.get("tag") else "",
                    "ship_id": sid,
                    "ship_name_zh": meta.name_zh if meta else "未知舰艇",
                    "ship_name_en": meta.name_en if meta else f"Unknown #{sid}",
                    "ship_tier": meta.tier if meta else 0,
                    "ship_type": meta.ship_type if meta else "",
                    "ship_icon": meta.icon_small if meta else "",
                    "hidden_profile": hidden,
                    "last_battle_time": last_bt,
                    "last_battle_days": last_bt_days,
                    "account_battles": acct_battles if not hidden else None,
                    "account_wr": acct_wr if not hidden else None,
                    "account_pr": None,
                    "weighted_wr": acct_wr if not hidden else None,
                    "stats_status": init_stats_status,
                    "stats_retry_at": None,
                    "ship_battles": None,
                    "ship_wr": None,
                    "ship_avg_damage": None,
                    "ship_pr": None,
                    "predicted_rating": None,
                    "predicted_tier": pred_tier,
                    "predicted_color": "#64748b",
                    "predicted_confidence": pred_conf,
                    "predicted_breakdown": {},
                    "pre_ship_snapshot": None,
                    "pre_account_battles": acct_battles or 0,
                    "post_status": init_post_status,
                    "actual_battles_delta": 0,
                    "actual_damage": None,
                    "actual_frags": None,
                    "actual_xp": None,
                    "actual_spotting": None,
                    "actual_potential": None,
                    "actual_planes": None,
                    "actual_survived": None,
                    "actual_win": None,
                    "actual_pr": None,
                    "actual_rating": None,
                    "actual_tier": None,
                    "actual_color": None,
                    "rating_delta": None,
                    "performance_tag": None,
                    "highlight_tags": ["self"] if is_self else [],
                }
            )

        self_clan = next((p.get("clan_tag") for p in players if p.get("is_self")), None)
        _apply_highlights(players, self_clan)

        match_id = existing_match_id or uuid.uuid4().hex
        # Anchor live-match post-game tracking to server UTC time so client timezone skew
        # (e.g. WoWS local dateTime parsed as UTC) can never expire deadline_at prematurely.
        effective_started_at = (
            now if (not skip_postgame and abs(started_at - now) > 900) else started_at
        )
        deadline_at = None if unsupported_mode else (now + POSTGAME_HORIZON_SECONDS)
        match_doc: dict[str, Any] = {
            "id": match_id,
            "owner_account_id": owner_account_id,
            "ingest_idempotency_key": idem_key,
            "correlation_key": corr_key,
            "realm": realm,
            "map_name": map_name,
            "map_display_name": map_display_name or map_name,
            "match_group": match_group,
            "game_logic": game_logic,
            "started_at": effective_started_at,
            "ended_at": None,
            "deadline_at": deadline_at,
            "status": "unsupported_mode" if unsupported_mode else "live",
            "outcome": "unknown",
            "rating_model_version": RATING_V2_MODEL_VERSION,
            "coverage": _compute_coverage(players, unsupported_mode=unsupported_mode),
            "summary": _build_match_summary({"match_group": match_group}, players, lang=lang),
            "players": players,
            "created_at": now,
            "updated_at": now,
        }
        def _commit_stage1() -> tuple[dict[str, Any], bool]:
            with self.accounts.db.transaction() as tx:
                # Always re-check by (owner_account_id, idem_key) inside the write transaction so
                # concurrent ingests (e.g. prod + staging desktop clients sharing SQLite) never collide
                # on UNIQUE(owner_account_id, ingest_idempotency_key).
                latest = self.accounts.get_live_match_by_idempotency(
                    owner_account_id, idem_key, tx=tx
                )
                if latest is None and existing_match_id is not None:
                    latest = self.accounts.get_live_match_internal(existing_match_id, tx=tx)
                if latest is not None:
                    is_protected = (
                        not force_refresh
                        or _has_any_result(latest, latest.get("players") or [])
                    )
                    if is_protected:
                        return latest, False
                    match_doc["id"] = str(latest["id"])
                    match_doc["coverage"] = _preserve_replay_coverage(
                        match_doc["coverage"], latest.get("coverage")
                    )
                self.accounts.save_live_match(match_doc, tx=tx)
                return match_doc, True

        saved_doc: dict[str, Any] | None = None
        should_run_stage2 = False
        for db_attempt in range(3):
            try:
                saved_doc, should_run_stage2 = await asyncio.to_thread(_commit_stage1)
                break
            except RuntimeError as db_exc:
                err_low = str(db_exc).lower()
                is_busy = "database is locked" in err_low or "sqlite_busy" in err_low
                if not is_busy or db_attempt == 2:
                    raise
                await self._sleep(0.15 * (db_attempt + 1) + random.uniform(0.0, 0.1))

        assert saved_doc is not None
        if not should_run_stage2:
            if (saved_doc.get("coverage") or {}).get("local_replay_unavailable") and (
                saved_doc.get("coverage") or {}
            ).get("result_source") != "replay":
                await asyncio.to_thread(self.hydrate_teammate_replay_status, [saved_doc])
            # If a peer process (e.g. prod vs staging) inserted this live match moments ago,
            # relay its Stage-2 completion to our local WebSocket without duplicating WG calls.
            saved_id = str(saved_doc["id"])
            if (
                saved_doc.get("status") == "live"
                and saved_id not in self._retry_generations
                and any(
                    not p.get("is_bot")
                    and not p.get("hidden_profile")
                    and p.get("predicted_tier") == "pending"
                    for p in (saved_doc.get("players") or [])
                )
            ):
                relay_task = asyncio.create_task(
                    self._relay_external_stage2(
                        saved_id,
                        owner_account_id,
                        initial_updated_at=int(saved_doc.get("updated_at") or 0),
                    ),
                    name=f"radar-relay-{saved_id[:8]}",
                )
                self._track_bg_task(relay_task)
            return saved_doc, False

        match_id = str(saved_doc["id"])
        if (saved_doc.get("coverage") or {}).get("local_replay_unavailable") and (
            saved_doc.get("coverage") or {}
        ).get("result_source") != "replay":
            await asyncio.to_thread(self.hydrate_teammate_replay_status, [saved_doc])
        self.events.publish_to_account(
            owner_account_id, {"type": "radar.stage1", "match": serialize_match_for_client(saved_doc)}
        )

        # Launch Stage 2 per-player ship stats & Predicted Rating enrichment asynchronously
        task = asyncio.create_task(
            self._run_stage2(
                match_id,
                owner_account_id,
                lang=lang,
                skip_postgame=skip_postgame,
                stage1_name_failed=name_batch_failed,
                stage1_info_failed=info_batch_failed,
                stage1_clan_failed=clan_batch_failed,
            ),
            name=f"radar-stage2-{match_id[:8]}",
        )
        self._track_bg_task(task)
        return saved_doc, True

    async def _run_stage2(
        self,
        match_id: str,
        owner_account_id: str,
        *,
        lang: str = "zh",
        skip_postgame: bool = False,
        stage1_name_failed: bool = False,
        stage1_info_failed: bool = False,
        stage1_clan_failed: bool = False,
    ) -> None:
        generation = self._retry_generations.get(match_id, 0) + 1
        self._retry_generations[match_id] = generation
        spawned_retries = False
        try:
            match_doc = self.accounts.get_live_match_internal(match_id)
            if match_doc is None:
                return

            realm: Realm = match_doc["realm"]  # type: ignore[assignment]
            match_started_at = int(match_doc["started_at"])
            retry_deadline = time.monotonic() + STAGE2_RETRY_MAX_CUMULATIVE_SECONDS
            stats_bucket, mode_extra = normalize_match_bucket(match_doc["match_group"])
            unsupported_mode = stats_bucket is None or skip_postgame
            ranked = is_ranked(match_doc["match_group"])

            expected_map = self.repo.get_pr_expected_map()
            ships_meta = self.repo.get_ships_map()
            pop_baselines = self.accounts.get_ship_population_baselines()

            players = match_doc["players"]
            pop_samples: list[dict[str, float | int]] = []

            needs_name_keys: set[tuple[str, str, int]] = (
                {
                    _player_match_key(p)
                    for p in players
                    if not p.get("is_bot")
                    and not p.get("hidden_profile")
                    and not p.get("account_id")
                    and p.get("stats_status") != "unavailable"
                }
                if stage1_name_failed
                else set()
            )
            needs_info_keys: set[tuple[str, str, int]] = (
                {
                    _player_match_key(p)
                    for p in players
                    if not p.get("is_bot")
                    and not p.get("hidden_profile")
                    and p.get("account_id")
                    and p.get("account_battles") is None
                    and p.get("stats_status") != "unavailable"
                }
                if stage1_info_failed
                else set()
            )
            needs_clan_keys: set[tuple[str, str, int]] = (
                {
                    _player_match_key(p)
                    for p in players
                    if not p.get("is_bot")
                    and p.get("account_id")
                    and not p.get("clan_tag")
                    and p.get("stats_status") != "unavailable"
                }
                if stage1_clan_failed
                else set()
            )

            guildmate_aids: set[int] = (
                await asyncio.to_thread(
                    self.accounts.get_verified_guildmate_account_ids,
                    realm,
                    default_guild_id=self.default_guild_id,
                )
                if needs_name_keys
                else set()
            )

            async def _publish_player_if_live(player: dict[str, Any]) -> None:
                if await self._is_match_stopped(match_id, generation):
                    return
                self.events.publish_to_account(
                    owner_account_id,
                    {
                        "type": "radar.player_resolved",
                        "match_id": match_id,
                        "player": serialize_player_for_client(player),
                    },
                )

            async def _purge_hidden_scores(aid_val: int) -> None:
                purge = getattr(self.accounts, "delete_player_match_scores", None)
                if callable(purge):
                    await asyncio.to_thread(purge, realm, aid_val)

            async def _run_batch_stage1_recovery(*, emit_events: bool) -> list[dict[str, Any]]:
                """Execute one batched recovery round for unresolved names, account info, and clans.

                Keeps WG calls O(1) per endpoint per wave regardless of lobby size.
                """
                if not self.wg.application_id:
                    return []
                updated: dict[tuple[str, str, int], dict[str, Any]] = {}
                to_emit: dict[tuple[str, str, int], dict[str, Any]] = {}

                if needs_name_keys:
                    unresolved_name_players = [p for p in players if _player_match_key(p) in needs_name_keys]
                    retry_names = [
                        str(p.get("nickname") or "").strip()
                        for p in unresolved_name_players
                        if str(p.get("nickname") or "").strip()
                    ]
                    cached_names = await asyncio.to_thread(self.accounts.get_cached_names, realm, retry_names)
                    still_missing = [n for n in retry_names if n.lower() not in cached_names]
                    batch_resolved: dict[str, tuple[int, str]] = dict(cached_names)
                    batch_ok = True
                    if still_missing:
                        try:
                            exact_batch = await self.wg.search_accounts_exact_batch(
                                realm, still_missing, priority=PRIORITY_RADAR
                            )
                            new_cache: list[tuple[int, str]] = []
                            for low, entry in exact_batch.items():
                                aid_val = int(entry["account_id"])
                                rn = str(entry["nickname"])
                                batch_resolved[low] = (aid_val, rn)
                                new_cache.append((aid_val, rn))
                            if new_cache:
                                await asyncio.to_thread(self.accounts.upsert_cached_names, realm, new_cache)
                        except Exception as exc:
                            batch_ok = False
                            logger.warning("Radar stage2 batch name recovery failed on {}: {}", realm, exc)

                    for p in unresolved_name_players:
                        pkey = _player_match_key(p)
                        low = str(p.get("nickname") or "").strip().lower()
                        hit = batch_resolved.get(low)
                        if hit is not None:
                            aid_val = hit[0]
                            p["account_id"] = aid_val
                            p["is_guildmate"] = aid_val in guildmate_aids
                            needs_name_keys.discard(pkey)
                            needs_info_keys.add(pkey)
                            needs_clan_keys.add(pkey)
                        elif batch_ok:
                            needs_name_keys.discard(pkey)
                            _mark_player_unavailable(p, unsupported_mode=unsupported_mode)
                            updated[pkey] = p
                            to_emit[pkey] = p

                missing_info_players = [
                    p
                    for p in players
                    if _player_match_key(p) in needs_info_keys
                    and p.get("account_id")
                    and not p.get("hidden_profile")
                ]
                clan_recovery_players = [
                    p
                    for p in players
                    if _player_match_key(p) in needs_clan_keys
                    and p.get("account_id")
                    and not p.get("clan_tag")
                ]
                info_aids = list({int(p["account_id"]) for p in missing_info_players})
                clan_aids = list({int(p["account_id"]) for p in clan_recovery_players})

                info_res: dict[int, dict[str, Any]] | BaseException | None = None
                clan_res: dict[int, dict[str, Any] | None] | BaseException | None = None
                if info_aids and clan_aids:
                    info_res, clan_res = await asyncio.gather(
                        self.wg.get_accounts_info_batch(realm, info_aids, priority=PRIORITY_RADAR),
                        self.wg.get_accounts_clan_batch(realm, clan_aids, priority=PRIORITY_RADAR),
                        return_exceptions=True,
                    )
                elif info_aids:
                    try:
                        info_res = await self.wg.get_accounts_info_batch(realm, info_aids, priority=PRIORITY_RADAR)
                    except Exception as exc:
                        info_res = exc
                elif clan_aids:
                    try:
                        clan_res = await self.wg.get_accounts_clan_batch(realm, clan_aids, priority=PRIORITY_RADAR)
                    except Exception as exc:
                        clan_res = exc

                # Apply clans first so any newly discovered hidden_profile event already carries clan_tag.
                if isinstance(clan_res, BaseException):
                    logger.debug("Radar stage2 batch /clans/accountinfo recovery failed on {}: {}", realm, clan_res)
                elif isinstance(clan_res, dict):
                    for p in clan_recovery_players:
                        pkey = _player_match_key(p)
                        c = clan_res.get(int(p["account_id"]))
                        needs_clan_keys.discard(pkey)
                        if c and c.get("tag"):
                            p["clan_tag"] = str(c["tag"])
                            if p.get("stats_status") == "ok" or p.get("hidden_profile"):
                                updated[pkey] = p
                                to_emit[pkey] = p

                if isinstance(info_res, BaseException):
                    logger.warning("Radar stage2 batch /account/info recovery failed on {}: {}", realm, info_res)
                elif isinstance(info_res, dict):
                    now_s2 = int(time.time())
                    for p in missing_info_players:
                        pkey = _player_match_key(p)
                        aid_val = int(p["account_id"])
                        info = info_res.get(aid_val)
                        needs_info_keys.discard(pkey)
                        if info is not None:
                            _apply_account_info(p, info, now=now_s2, unsupported_mode=unsupported_mode)
                            if p.get("hidden_profile"):
                                await _purge_hidden_scores(aid_val)
                                updated[pkey] = p
                                to_emit[pkey] = p
                            elif p.get("stats_status") == "ok":
                                # Player already finished /ships/stats/ while /account/info/ was down;
                                # check late-baseline validity and persist newly hydrated account info.
                                if (
                                    int(p.get("last_battle_time") or 0) >= (match_started_at - 60)
                                    and not unsupported_mode
                                    and not p.get("post_source")
                                ):
                                    p["pre_ship_snapshot"] = None
                                    p["post_status"] = "unresolved"
                                updated[pkey] = p
                                to_emit[pkey] = p
                        else:
                            if p.get("stats_status") != "ok":
                                _mark_player_unavailable(p, unsupported_mode=unsupported_mode)
                                updated[pkey] = p
                                to_emit[pkey] = p

                if emit_events:
                    for p in to_emit.values():
                        await _publish_player_if_live(p)
                return list(updated.values())

            # Fast batch recovery for any Stage-1 transient failures before per-player fan-out
            if self.wg.application_id and (needs_name_keys or needs_info_keys or needs_clan_keys):
                await _run_batch_stage1_recovery(emit_events=True)

            async def _enrich_player(
                p: dict[str, Any],
                target_pop_samples: list[dict[str, float | int]],
                *,
                is_retry: bool = False,
            ) -> bool:
                if p.get("is_bot") or p.get("hidden_profile") or p.get("stats_status") == "unavailable":
                    return True
                if not self.wg.application_id:
                    # No WG key configured: stats can never load, so say so instead of "loading" forever.
                    _mark_player_unavailable(p, unsupported_mode=unsupported_mode)
                    return True
                pkey = _player_match_key(p)
                if not p.get("account_id"):
                    # Name resolution stays strictly batched in _retry_stage1_batches (never N* singleton calls).
                    return pkey not in needs_name_keys

                aid = int(p["account_id"])
                sid = int(p["ship_id"])

                # Fetch trimmed PvP ship stats (cached 15m) for Account PR + Class/Tier + Active Ship.
                # Note: even if /account/info/ failed (pkey in needs_info_keys), proceed with /ships/stats/
                # so display predictions and pre_ship_snapshot are never blocked by an /account/info/ outage.
                fields = RADAR_SHIP_FIELDS
                extra = mode_extra
                if mode_extra == "rank_solo":
                    fields = f"{RADAR_SHIP_FIELDS},rank_solo"
                elif mode_extra == "pve":
                    fields = f"{RADAR_SHIP_FIELDS},pve"

                # Fetch fresh uncached ship stats when post-game tracking is active so pre-match
                # baselines never come from a 15-minute-old display cache!
                try:
                    raw_ships = await self.wg.get_account_ships_stats(
                        realm,
                        aid,
                        extra=extra,
                        fields=fields,
                        priority=PRIORITY_RADAR,
                        use_cache=unsupported_mode,
                        bypass_cache=not unsupported_mode,
                    )
                except Exception as exc:
                    logger.warning("Radar stage2 ships/stats failed for {}:{}: {}", realm, aid, exc)
                    return False

                pr_rows: list[tuple[int, int, float, float, float]] = []
                ct_battles = ct_wins = 0
                ct_pr_rows: list[tuple[int, int, float, float, float]] = []
                active_ship_entry: dict[str, Any] | None = None
                target_tier = int(p.get("ship_tier") or 0)
                target_type = str(p.get("ship_type") or "")

                for entry in raw_ships:
                    esid = int(entry.get("ship_id") or 0)
                    if esid == sid:
                        active_ship_entry = entry
                    b = extract_mode_bucket(entry, "pvp")
                    if b["battles"] <= 0:
                        continue
                    pr_rows.append((esid, b["battles"], b["damage_dealt"], b["frags"], b["wins"]))
                    meta = ships_meta.get(esid)
                    if meta and target_type and meta.ship_type == target_type and abs(meta.tier - target_tier) <= 1:
                        ct_battles += b["battles"]
                        ct_wins += b["wins"]
                        ct_pr_rows.append((esid, b["battles"], b["damage_dealt"], b["frags"], b["wins"]))
                    if esid == sid and b["battles"] >= 10:
                        target_pop_samples.append(
                            {
                                "ship_id": esid,
                                "battles": b["battles"],
                                "avg_spotting": b["damage_scouting"] / b["battles"],
                                "avg_potential": (b["art_agro"] + b["torpedo_agro"]) / b["battles"],
                                "avg_planes": b["planes_killed"] / b["battles"],
                                "avg_survival": b["survived_battles"] / b["battles"],
                            }
                        )

                if ranked:
                    p.update(_ranked_record(raw_ships, sid))

                acct_pr = calculate_pr_aggregate(pr_rows, expected_map) if pr_rows else 0.0
                acct_pr_info = classify_pr(acct_pr)
                p["account_pr"] = acct_pr_info.value
                if pr_rows:
                    normalized = summarize_ship_normalized_pr(pr_rows, expected_map, ships_meta)
                    p["account_ship_norm_pr"] = round(normalized.ship_norm_pr)

                class_tier_stats = None
                if ct_battles >= 10:
                    class_tier_stats = {
                        "battles": ct_battles,
                        "win_rate": round((ct_wins / ct_battles) * 100.0, 2),
                        "pr": calculate_pr_aggregate(ct_pr_rows, expected_map),
                    }

                # Guard against late recovery capturing post-match counters as pre_ship_snapshot
                # (which could otherwise misattribute a subsequent battle as api_exact for this match).
                lbt = int(p.get("last_battle_time") or 0)
                battle_already_recorded = lbt > 0 and lbt >= (match_started_at - 60)
                past_baseline_budget = is_retry and time.monotonic() > retry_deadline
                can_capture_baseline = (
                    stats_bucket is not None
                    # A response without ranked statistics is not a player without ranked battles.
                    and (not ranked or _ranked_loaded(raw_ships))
                    and not battle_already_recorded
                    and not past_baseline_budget
                )

                ship_stats_view = None
                if active_ship_entry is not None:
                    sb = extract_mode_bucket(active_ship_entry, "pvp")
                    if sb["battles"] > 0:
                        swr = round((sb["wins"] / sb["battles"]) * 100.0, 2)
                        savg = int(round(sb["damage_dealt"] / sb["battles"]))
                        spr = classify_pr(
                            calculate_pr_single_ship(
                                sb["battles"],
                                sb["damage_dealt"],
                                sb["frags"],
                                sb["wins"],
                                expected_map.get(sid),
                            )
                        ).value
                        p["ship_battles"] = sb["battles"]
                        p["ship_wr"] = swr
                        p["ship_avg_damage"] = savg
                        p["ship_pr"] = spr
                        ship_stats_view = _ship_averages(sb)
                    else:
                        p["ship_battles"] = 0
                        p["ship_wr"] = 0.0
                        p["ship_avg_damage"] = 0
                        p["ship_pr"] = 0
                    if ranked:
                        # Both modes tell how the player does in this ship, and some ships only see ranked.
                        rb = _ranked_bucket(active_ship_entry)
                        if rb and rb["battles"] > 0:
                            ship_stats_view = _ship_averages(_with_ranked(sb, rb, target_type))

                    # Capture mode-specific pre-match snapshot for post-game diff (never touches legacy ship_snapshots!)
                    if can_capture_baseline:
                        p["pre_ship_snapshot"] = (
                            _ranked_bucket(active_ship_entry)
                            if ranked
                            else extract_mode_bucket(active_ship_entry, stats_bucket)
                        )
                    elif stats_bucket is not None:
                        p["pre_ship_snapshot"] = None
                else:
                    p["ship_battles"] = 0
                    p["ship_wr"] = 0.0
                    p["ship_avg_damage"] = 0
                    p["ship_pr"] = 0
                    if can_capture_baseline:
                        p["pre_ship_snapshot"] = {
                            "battles": 0,
                            "wins": 0,
                            "survived_battles": 0,
                            "damage_dealt": 0,
                            "frags": 0,
                            "xp": 0,
                            "damage_scouting": 0,
                            "art_agro": 0,
                            "torpedo_agro": 0,
                            "planes_killed": 0,
                            "main_hits": 0,
                            "main_shots": 0,
                        }
                    elif stats_bucket is not None:
                        p["pre_ship_snapshot"] = None

                # If /account/info/ was unavailable, derive fallback PvP battle count & WR from pr_rows
                # so predicted_rating still renders cleanly while batch info recovery runs.
                eff_acct_battles = int(p["account_battles"]) if p.get("account_battles") is not None else 0
                eff_acct_wr = float(p["account_wr"]) if p.get("account_wr") is not None else None
                if p.get("account_battles") is None and pr_rows:
                    derived_b = sum(row_b for _, row_b, _, _, _ in pr_rows)
                    derived_w = sum(row_w for _, _, _, _, row_w in pr_rows)
                    eff_acct_battles = derived_b
                    if derived_b > 0 and eff_acct_wr is None:
                        eff_acct_wr = round((derived_w / derived_b) * 100.0, 2)
                acct_wr_val = eff_acct_wr if eff_acct_wr is not None else 50.0
                ship_wr_val = float(p["ship_wr"]) if p.get("ship_wr") is not None else acct_wr_val
                p["weighted_wr"] = compute_weighted_wr(
                    account_battles=eff_acct_battles,
                    account_wr=acct_wr_val,
                    ship_battles=int(p.get("ship_battles") or 0),
                    ship_wr=ship_wr_val,
                    class_tier_battles=ct_battles,
                    class_tier_wr=class_tier_stats["win_rate"] if class_tier_stats else None,
                )

                pred = predict_player_rating(
                    ship_id=sid,
                    tier=target_tier,
                    ship_type=target_type,
                    hidden_profile=False,
                    account_battles=eff_acct_battles,
                    account_wr=acct_wr_val,
                    account_pr=float(acct_pr),
                    ship_stats=ship_stats_view,
                    class_tier_stats=class_tier_stats,
                    expected_map=expected_map,
                    ships_meta=ships_meta,
                    population_baselines=pop_baselines,
                    first_battle_in_ship=(
                        bool(pr_rows)
                        and _confirmed_unplayed(active_ship_entry)
                        and (not ranked or p.get("ranked_ship_battles") == 0)
                    ),
                )
                p["predicted_rating"] = pred["predicted_rating"]
                p["predicted_tier"] = pred["tier_key"]
                p["predicted_color"] = pred["color"]
                p["predicted_confidence"] = pred["confidence"]
                p["predicted_breakdown"] = pred["breakdown"]
                if not p.get("post_source"):
                    p["expected_source"] = pred["breakdown"].get("expected_source")
                    if not unsupported_mode:
                        if battle_already_recorded or past_baseline_budget:
                            p["post_status"] = "unresolved"
                        elif p.get("post_status") == "unresolved":
                            p["post_status"] = "pending"
                p["stats_status"] = "ok"
                p["stats_retry_at"] = None

                await _publish_player_if_live(p)
                return True

            # Bounded concurrency (4 tasks queued cleanly through WG priority limiter)
            sem = asyncio.Semaphore(4)
            failed_ship_players: list[tuple[dict[str, Any], float]] = []

            async def _bounded(player: dict[str, Any]) -> None:
                pkey = _player_match_key(player)
                try:
                    async with sem:
                        ok = await _enrich_player(player, pop_samples, is_retry=False)
                except Exception as exc:
                    logger.warning(
                        "Radar stage2 player enrichment error for match {} player {}: {}",
                        match_id[:8],
                        player.get("account_id") or player.get("nickname"),
                        exc,
                    )
                    ok = False
                if not ok:
                    first_delay = self._compute_retry_delay(0)
                    if first_delay <= STAGE2_RETRY_MAX_CUMULATIVE_SECONDS:
                        player["stats_status"] = "retrying"
                        player["stats_retry_at"] = int((time.time() + first_delay) * 1000)
                        # Players missing account_id stay in batched _retry_stage1_batches instead of
                        # spawning N per-player tasks.
                        if pkey not in needs_name_keys:
                            failed_ship_players.append((player, first_delay))
                    else:
                        _mark_player_unavailable(player, unsupported_mode=unsupported_mode)
                        needs_name_keys.discard(pkey)
                    await _publish_player_if_live(player)

            await asyncio.gather(*[_bounded(p) for p in players], return_exceptions=True)

            if pop_samples:
                await asyncio.to_thread(self.accounts.record_ship_population_samples, pop_samples)

            saved_doc = await asyncio.to_thread(
                self._merge_stage2_and_save,
                match_id,
                players,
                lang=lang,
                unsupported_mode=unsupported_mode,
            )
            if saved_doc is None:
                return

            if (saved_doc.get("coverage") or {}).get("local_replay_unavailable") and (
                saved_doc.get("coverage") or {}
            ).get("result_source") != "replay":
                await asyncio.to_thread(self.hydrate_teammate_replay_status, [saved_doc])
            self.events.publish_to_account(
                owner_account_id,
                {"type": "radar.completed", "match": serialize_match_for_client(saved_doc)},
            )
            self.schedule_vortex_xp_sampling(realm, saved_doc.get("players") or [])

            # Schedule server-side Honker post-game resolution job (30-min horizon!)
            has_replay = (saved_doc.get("coverage") or {}).get("result_source") == "replay"
            if (
                not unsupported_mode
                and not has_replay
                and saved_doc.get("status") not in ("completed", "partial")
                and self.repo.dbm.postgame_queue is not None
            ):
                self.repo.dbm.postgame_queue.enqueue(
                    {"type": "poll_postgame", "match_id": match_id, "attempt": 0, "lang": lang, "single_shot": False},
                    delay=float(POSTGAME_POLL_DELAYS[0]),
                )

            # Spawn background retry tasks (1 batched Stage-1 recovery task + independent per-player
            # /ships/stats/ tasks) so healthy players and the ingest lock are never blocked by WG 504s.
            has_batch_retries = bool(
                self.wg.application_id and (needs_name_keys or needs_info_keys or needs_clan_keys)
            )
            if (has_batch_retries or failed_ship_players) and saved_doc.get("status") not in ("completed", "partial"):
                coordinator = _MatchRetryCoordinator(
                    self,
                    match_id=match_id,
                    owner_account_id=owner_account_id,
                    lang=lang,
                    unsupported_mode=unsupported_mode,
                    generation=generation,
                    active_count=(1 if has_batch_retries else 0) + len(failed_ship_players),
                )

                async def _retry_stage1_batches() -> None:
                    cumulative_wait = 0.0
                    retry_idx = 0
                    delay = self._compute_retry_delay(0)
                    pending_ship_players: dict[tuple[str, str, int], dict[str, Any]] = {}
                    stopped_early = False
                    try:
                        while (
                            (needs_name_keys or needs_info_keys or needs_clan_keys or pending_ship_players)
                            and cumulative_wait + delay <= STAGE2_RETRY_MAX_CUMULATIVE_SECONDS
                            and time.monotonic() + delay <= retry_deadline
                        ):
                            await self._sleep(delay)
                            cumulative_wait += delay

                            if await self._is_match_stopped(match_id, generation):
                                stopped_early = True
                                break

                            had_name_keys = set(needs_name_keys)
                            updated_batch = await _run_batch_stage1_recovery(emit_events=True)
                            for p in updated_batch:
                                coordinator.record_update(p, [])

                            # Queue /ships/stats/ enrichment for any player whose account_id just resolved
                            for p in players:
                                pk = _player_match_key(p)
                                if (
                                    pk in had_name_keys
                                    and pk not in needs_name_keys
                                    and p.get("account_id")
                                    and not p.get("hidden_profile")
                                    and p.get("stats_status") not in ("ok", "unavailable")
                                ):
                                    pending_ship_players[pk] = p

                            if pending_ship_players:
                                async def _enrich_recovered(pk_item: tuple[str, str, int], pl: dict[str, Any]) -> None:
                                    local_samples: list[dict[str, float | int]] = []
                                    try:
                                        async with sem:
                                            ok_s = await _enrich_player(pl, local_samples, is_retry=True)
                                    except Exception:
                                        ok_s = False
                                    if ok_s:
                                        pending_ship_players.pop(pk_item, None)
                                        coordinator.record_update(pl, local_samples)

                                await asyncio.gather(
                                    *[_enrich_recovered(pk_i, pl_i) for pk_i, pl_i in list(pending_ship_players.items())]
                                )

                            if not (needs_name_keys or needs_info_keys or needs_clan_keys or pending_ship_players):
                                break

                            retry_idx += 1
                            next_delay = self._compute_retry_delay(retry_idx)
                            if (
                                cumulative_wait + next_delay > STAGE2_RETRY_MAX_CUMULATIVE_SECONDS
                                or time.monotonic() + next_delay > retry_deadline
                            ):
                                break
                            delay = next_delay
                            next_retry_ms = int((time.time() + delay) * 1000)
                            for p in players:
                                pk = _player_match_key(p)
                                if pk in needs_name_keys or pk in pending_ship_players:
                                    p["stats_status"] = "retrying"
                                    p["stats_retry_at"] = next_retry_ms
                                    await _publish_player_if_live(p)

                        if not stopped_early and not await self._is_match_stopped(match_id, generation):
                            for p in players:
                                pk = _player_match_key(p)
                                if (
                                    (pk in needs_name_keys or pk in pending_ship_players)
                                    and p.get("stats_status") != "ok"
                                    and not p.get("hidden_profile")
                                ):
                                    _mark_player_unavailable(p, unsupported_mode=unsupported_mode)
                                    await _publish_player_if_live(p)
                                    coordinator.record_update(p, [])
                    except asyncio.CancelledError:
                        coordinator.task_cancelled()
                        raise
                    except Exception as exc:
                        logger.warning("Radar stage2 batch retry failed for match {}: {}", match_id[:8], exc)
                        if not await self._is_match_stopped(match_id, generation):
                            for p in players:
                                pk = _player_match_key(p)
                                if (
                                    (pk in needs_name_keys or pk in pending_ship_players)
                                    and p.get("stats_status") != "ok"
                                    and not p.get("hidden_profile")
                                ):
                                    _mark_player_unavailable(p, unsupported_mode=unsupported_mode)
                                    await _publish_player_if_live(p)
                                    coordinator.record_update(p, [])
                    await coordinator.task_finished()

                async def _retry_player(player: dict[str, Any], first_delay: float) -> None:
                    cumulative_wait = 0.0
                    retry_idx = 0
                    delay = first_delay
                    recovered = False
                    stopped_early = False
                    try:
                        while (
                            cumulative_wait + delay <= STAGE2_RETRY_MAX_CUMULATIVE_SECONDS
                            and time.monotonic() + delay <= retry_deadline
                        ):
                            await self._sleep(delay)
                            cumulative_wait += delay

                            if await self._is_match_stopped(match_id, generation):
                                stopped_early = True
                                break

                            local_samples: list[dict[str, float | int]] = []
                            async with sem:
                                ok = await _enrich_player(player, local_samples, is_retry=True)
                            if ok:
                                coordinator.record_update(player, local_samples)
                                recovered = True
                                break

                            retry_idx += 1
                            next_delay = self._compute_retry_delay(retry_idx)
                            if (
                                cumulative_wait + next_delay > STAGE2_RETRY_MAX_CUMULATIVE_SECONDS
                                or time.monotonic() + next_delay > retry_deadline
                            ):
                                break
                            delay = next_delay
                            player["stats_status"] = "retrying"
                            player["stats_retry_at"] = int((time.time() + delay) * 1000)
                            await _publish_player_if_live(player)

                        if not recovered and not stopped_early and not await self._is_match_stopped(
                            match_id, generation
                        ):
                            _mark_player_unavailable(player, unsupported_mode=unsupported_mode)
                            await _publish_player_if_live(player)
                            coordinator.record_update(player, [])
                    except asyncio.CancelledError:
                        coordinator.task_cancelled()
                        raise
                    except Exception as exc:
                        logger.warning(
                            "Radar stage2 retry task failed for match {} player {}: {}",
                            match_id[:8],
                            player.get("account_id") or player.get("nickname"),
                            exc,
                        )
                        # Never leave the player persisted as "retrying" with nothing left to retry it.
                        if player.get("stats_status") != "ok" and not await self._is_match_stopped(
                            match_id, generation
                        ):
                            _mark_player_unavailable(player, unsupported_mode=unsupported_mode)
                            await _publish_player_if_live(player)
                            coordinator.record_update(player, [])
                    await coordinator.task_finished()

                spawned_retries = True
                if has_batch_retries:
                    btask = asyncio.create_task(
                        _retry_stage1_batches(),
                        name=f"radar-retry-batch-{match_id[:8]}",
                    )
                    self._track_bg_task(btask)
                for failed_p, initial_delay in failed_ship_players:
                    rtask = asyncio.create_task(
                        _retry_player(failed_p, initial_delay),
                        name=f"radar-retry-{match_id[:8]}-{failed_p.get('account_id') or failed_p.get('nickname')}",
                    )
                    self._track_bg_task(rtask)
        finally:
            self._active_user_ingests.discard(owner_account_id)
            if not spawned_retries and self._retry_generations.get(match_id) == generation:
                self._retry_generations.pop(match_id, None)

    def _merge_stage2_and_save(
        self,
        match_id: str,
        enriched_players: list[dict[str, Any]],
        *,
        lang: str,
        unsupported_mode: bool,
        skip_if_terminal: bool = False,
    ) -> dict[str, Any] | None:
        """Re-read latest match inside a write transaction and merge Stage-2 fields without clobbering replay data."""
        enriched_by_key = {_player_match_key(p): p for p in enriched_players}
        with self.accounts.db.transaction() as tx:
            latest = self.accounts.get_live_match_internal(match_id, tx=tx)
            if latest is None:
                return None
            if skip_if_terminal and latest.get("status") in ("completed", "partial"):
                return None
            latest_players = latest.get("players") or []
            now_merge = int(time.time())
            deadline_at = int(latest.get("deadline_at") or 0)
            for lp in latest_players:
                src = enriched_by_key.get(_player_match_key(lp))
                if src is None:
                    continue
                for field in _STAGE2_PREMATCH_FIELDS:
                    if field not in src:
                        continue
                    if field == "account_id" and src[field] is None and lp.get("account_id") is not None:
                        continue
                    if field == "clan_tag" and not src[field] and lp.get("clan_tag"):
                        continue
                    if field == "hidden_profile" and not src[field] and lp.get("hidden_profile"):
                        continue
                    lp[field] = src[field]
                if (
                    not lp.get("post_source")
                    and lp.get("post_status") in ("pending", "unresolved", None)
                    and src.get("post_status") in ("pending", "hidden", "unresolved", "unsupported_mode")
                    and not (
                        lp.get("post_status") == "unresolved"
                        and src.get("post_status") == "pending"
                        and deadline_at > 0
                        and now_merge >= deadline_at
                    )
                ):
                    lp["post_status"] = src["post_status"]
                if not lp.get("post_source") and "expected_source" in src:
                    lp["expected_source"] = src["expected_source"]
                if (
                    lp.get("post_source") == "replay"
                    and lp.get("post_status") == "exact"
                    and lp.get("actual_rating") is not None
                ):
                    if lp.get("hidden_profile") or lp.get("predicted_rating") is None:
                        lp["rating_delta"] = None
                        lp["performance_tag"] = None
                    else:
                        delta = round(float(lp["actual_rating"]) - float(lp["predicted_rating"]), 2)
                        lp["rating_delta"] = delta
                        if delta >= 1.5:
                            lp["performance_tag"] = "overperformer"
                        elif delta <= -1.5:
                            lp["performance_tag"] = "underperformer"
                        else:
                            lp["performance_tag"] = "as_expected"

            old_cov = latest.get("coverage") or {}
            has_replay = old_cov.get("result_source") == "replay" or any(
                p.get("post_source") == "replay" for p in latest_players
            )
            _finalize_retrying_players_if_terminal(latest)
            self_clan = next((p.get("clan_tag") for p in latest_players if p.get("is_self")), None)
            _apply_highlights(latest_players, self_clan)
            latest["summary"] = _build_match_summary(latest, latest_players, lang=lang)
            new_cov = _compute_coverage(latest_players, unsupported_mode=unsupported_mode and not has_replay)
            latest["coverage"] = _preserve_replay_coverage(new_cov, old_cov)
            if not has_replay and latest.get("status") not in ("completed", "partial"):
                latest["status"] = "unsupported_mode" if unsupported_mode else "post_pending"
            self.accounts.save_live_match(latest, tx=tx)
            return latest

    # ------------------------------------------------------------------
    # Replay battle results (exact, all players incl. hidden; shared across squadmates)
    # ------------------------------------------------------------------
    async def ingest_replay_results(
        self,
        *,
        match_id: str,
        owner_account_id: str,
        client_version: str,
        results: dict[str, Any],
        lang: str = "zh",
        source: str | None = None,
        replay_header: dict[str, Any] | None = None,
        expected_arena_unique_id: int | None = None,
    ) -> dict[str, Any]:
        """Validate + store an uploaded replay results packet, then apply it to eligible copies."""
        match_out, _attachment = await self.ingest_replay_results_detailed(
            match_id=match_id,
            owner_account_id=owner_account_id,
            client_version=client_version,
            results=results,
            lang=lang,
            source=source,
            replay_header=replay_header,
            expected_arena_unique_id=expected_arena_unique_id,
        )
        return match_out

    async def ingest_replay_results_detailed(
        self,
        *,
        match_id: str,
        owner_account_id: str,
        client_version: str,
        results: dict[str, Any],
        lang: str = "zh",
        source: str | None = None,
        replay_header: dict[str, Any] | None = None,
        expected_arena_unique_id: int | None = None,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """Validate + store an uploaded replay results packet, returning `(serialized_match, attachment_meta)`."""
        match_doc = self.accounts.get_live_match_for_owner(match_id, owner_account_id)
        if match_doc is None:
            raise MatchNotFoundError("match_not_found")
        build = parse_build(client_version)
        if build is None:
            raise ReplayResultsError("bad_client_version")
        constants, constants_build = await self.replay_constants.get(build)
        normalized = await asyncio.to_thread(normalize_results, results, constants)

        arena_unique_id = int(normalized["arena_unique_id"])
        if (
            expected_arena_unique_id is not None
            and expected_arena_unique_id > 0
            and arena_unique_id != expected_arena_unique_id
        ):
            raise ReplayResultsError("arena_id_mismatch")

        realm = str(match_doc["realm"])
        key = roster_key(realm, [(p["name"], p["ship_id"]) for p in normalized["players"]])
        if key != match_roster_key(match_doc):
            raise ReplayResultsError("roster_mismatch")
        uploader = next(
            p for p in normalized["players"] if p["account_db_id"] == normalized["uploader_account_db_id"]
        )
        self_p = next((p for p in match_doc["players"] if p.get("is_self")), None)
        if self_p is None or str(self_p.get("nickname") or "").lower() != uploader["name"].lower():
            raise ReplayResultsError("uploader_mismatch")
        if int(self_p.get("ship_id") or 0) > 0 and int(self_p["ship_id"]) != int(uploader["ship_id"]):
            raise ReplayResultsError("uploader_mismatch")
        if self_p.get("account_id") and int(self_p["account_id"]) != int(uploader["account_db_id"]):
            raise ReplayResultsError("uploader_mismatch")

        header_started_at: int | None = None
        if replay_header:
            hdr_map = str(replay_header.get("map_name") or "").strip().lower()
            doc_map = str(match_doc.get("map_name") or "").strip().lower()
            if hdr_map and doc_map and hdr_map != doc_map:
                raise ReplayResultsError("map_mismatch")
            hdr_mode = str(replay_header.get("match_group") or "").strip().lower()
            doc_mode = str(match_doc.get("match_group") or "").strip().lower()
            if hdr_mode and doc_mode:
                hb, _ = normalize_match_bucket(hdr_mode)
                db, _ = normalize_match_bucket(doc_mode)
                if (hb or hdr_mode) != (db or doc_mode):
                    raise ReplayResultsError("mode_mismatch")
            raw_hdr_ts = replay_header.get("started_at")
            if isinstance(raw_hdr_ts, int) and not isinstance(raw_hdr_ts, bool) and raw_hdr_ts > 0:
                header_started_at = raw_hdr_ts
                if abs(header_started_at - int(match_doc["started_at"])) > 6 * 3600:
                    raise ReplayResultsError("time_mismatch")

        account = self.accounts.get_account_by_id(owner_account_id)
        uploader_db_id = int(normalized["uploader_account_db_id"])
        owner_exclusive_ids = (
            self.repo.list_exclusive_account_ids(account.binding_owner_id, realm)
            if account is not None
            else set()
        )
        is_verified_uploader = uploader_db_id in owner_exclusive_ids
        fingerprint = canonical_public_fingerprint(normalized)
        effective_source = source if source in ("watcher", "auto_scan", "manual") else None

        # Only verified uploads with a positive arena_unique_id may write to the shared replay cache
        # (prevents missing/zero arena IDs from colliding across different matches).
        if not is_verified_uploader or arena_unique_id <= 0:
            logger.info(
                "Replay upload for match {} applied owner-only (verified={}, arena={})",
                match_id[:8],
                is_verified_uploader,
                arena_unique_id,
            )
            updated_self = await asyncio.to_thread(
                self._apply_replay_to_match_tx,
                match_doc["id"],
                normalized,
                lang=lang,
                shared_key=None,
                preserve_existing_replay_rows=True,
                is_uploader_doc=True,
                replay_source=effective_source,
                replay_fingerprint=fingerprint,
                strict_arena_conflict=True,
                header_started_at=header_started_at,
                roster_hash=key,
            )
            if updated_self is None:
                raise MatchNotFoundError("match_not_found")
            doc_out, changed = updated_self
            if changed:
                self.events.publish_to_account(
                    doc_out["owner_account_id"],
                    {"type": "postgame.updated", "match": serialize_match_for_client(doc_out)},
                )
                # If a verified uploader fell back to owner-only (e.g. missing arena_unique_id),
                # waiting friendly teammates won't receive squad_shared and should refresh wait state.
                if is_verified_uploader:
                    notifications = await asyncio.to_thread(
                        self._compute_teammate_wait_notifications,
                        doc_out,
                    )
                    for target_owner_id, payload in notifications:
                        self.events.publish_to_account(target_owner_id, payload)
            attachment = {
                "state": "applied" if changed else "already_applied",
                "arena_unique_id": str(arena_unique_id) if arena_unique_id > 0 else None,
                "replay_player_count": sum(
                    1 for p in doc_out.get("players") or [] if p.get("post_source") == "replay"
                ),
            }
            return serialize_match_for_client(doc_out), attachment

        uploader_started_at = int(match_doc["started_at"])
        uploader_team_ids = _allowed_uploader_team_ids(
            normalized, uploader_account_db_id=uploader_db_id
        )

        # Atomic commit: verify owner match + arena/ambiguity guards + shared-cache merge + owner projection in one tx.
        merged, updated_self_doc, self_changed = await asyncio.to_thread(
            self._commit_verified_replay_upload_tx,
            match_id=match_doc["id"],
            owner_account_id=owner_account_id,
            roster_hash=key,
            realm=realm,
            arena_unique_id=arena_unique_id,
            match_started_at=uploader_started_at,
            game_build=build,
            constants_build=constants_build,
            normalized=normalized,
            lang=lang,
            replay_source=effective_source,
            replay_fingerprint=fingerprint,
            header_started_at=header_started_at,
        )
        logger.info(
            "Replay results stored for match {} (arena {}, build {}, constants {}, {} players, changed={})",
            match_id[:8],
            arena_unique_id,
            build,
            constants_build,
            len(normalized["players"]),
            self_changed,
        )
        if self_changed:
            self.events.publish_to_account(
                updated_self_doc["owner_account_id"],
                {"type": "postgame.updated", "match": serialize_match_for_client(updated_self_doc)},
            )

        sibling_anchor = header_started_at if header_started_at is not None else uploader_started_at
        siblings = await asyncio.to_thread(
            self.accounts.list_recent_live_matches,
            realm,
            since=sibling_anchor - REPLAY_MATCH_TIME_WINDOW_SECONDS,
            until=sibling_anchor + REPLAY_MATCH_TIME_WINDOW_SECONDS,
        )
        # Select at most one unambiguous closest match per other owner (never re-attach to another
        # rematch belonging to the uploader or fan out to two rematches of the same sibling).
        scoring_cache: dict[str, Any] = {}
        by_owner: dict[str, list[dict[str, Any]]] = {}
        for doc in siblings:
            if doc["id"] == match_doc["id"]:
                continue
            if doc["owner_account_id"] == owner_account_id:
                continue
            if match_roster_key(doc) != key:
                continue
            if abs(int(doc["started_at"]) - sibling_anchor) > REPLAY_MATCH_TIME_WINDOW_SECONDS:
                continue
            by_owner.setdefault(doc["owner_account_id"], []).append(doc)

        shared_match_ids: set[str] = set()
        for _sib_owner, owner_docs in by_owner.items():
            owner_docs.sort(key=lambda d: abs(int(d["started_at"]) - sibling_anchor))
            chosen_doc = owner_docs[0]
            if len(owner_docs) > 1:
                d0 = abs(int(owner_docs[0]["started_at"]) - sibling_anchor)
                d1 = abs(int(owner_docs[1]["started_at"]) - sibling_anchor)
                # If another match for this owner is equally close (within 60s), do not guess.
                if d1 <= d0 + 60:
                    continue
            res = await asyncio.to_thread(
                self._apply_replay_to_match_tx,
                chosen_doc["id"],
                merged,
                lang=lang,
                shared_key=(key, arena_unique_id),
                preserve_existing_replay_rows=False,
                is_uploader_doc=False,
                required_team_ids=uploader_team_ids,
                scoring_cache=scoring_cache,
                replay_source="squad_shared",
                replay_fingerprint=fingerprint,
            )
            if res is None:
                continue
            saved_doc, changed = res
            if changed:
                shared_match_ids.add(str(saved_doc["id"]))
                self.events.publish_to_account(
                    saved_doc["owner_account_id"],
                    {"type": "postgame.updated", "match": serialize_match_for_client(saved_doc)},
                )
        if self_changed:
            siblings_with_self = [
                updated_self_doc if s.get("id") == updated_self_doc.get("id") else s
                for s in siblings
            ]
            notifications = await asyncio.to_thread(
                self._compute_teammate_wait_notifications,
                updated_self_doc,
                siblings=siblings_with_self,
                skip_match_ids=shared_match_ids,
            )
            for target_owner_id, payload in notifications:
                self.events.publish_to_account(target_owner_id, payload)
        attachment = {
            "state": "applied" if self_changed else "already_applied",
            "arena_unique_id": str(arena_unique_id) if arena_unique_id > 0 else None,
            "replay_player_count": sum(
                1 for p in updated_self_doc.get("players") or [] if p.get("post_source") == "replay"
            ),
        }
        return serialize_match_for_client(updated_self_doc), attachment

    # ------------------------------------------------------------------
    # Concluded local incomplete replay & friendly teammate replay status
    # ------------------------------------------------------------------
    def _owner_exclusive_ids_cached(
        self,
        owner_account_id: str,
        realm: str,
        cache: dict[tuple[str, str], set[int]],
    ) -> set[int]:
        ck = (owner_account_id, realm)
        if ck not in cache:
            acct = self.accounts.get_account_by_id(owner_account_id)
            if acct is None or not acct.binding_owner_id:
                cache[ck] = set()
            else:
                cache[ck] = set(self.repo.list_exclusive_account_ids(acct.binding_owner_id, realm))
        return cache[ck]

    def _friendly_sibling_matches(
        self,
        match_doc: dict[str, Any],
        siblings: list[dict[str, Any]],
        *,
        exclusive_cache: dict[tuple[str, str], set[int]] | None = None,
    ) -> list[tuple[dict[str, Any], str, bool]]:
        """Return unambiguous closest sibling matches owned by verified friendly teammates.

        Requires BOTH sides to hold an exclusive WG account binding for their `is_self` player
        and to mutually agree that each other is a non-self friendly human in the same battle.
        Returns `(sibling_doc, nickname, is_known_ally)` where `is_known_ally` is True only for
        guildmates or same-clan teammates (preventing nickname disclosure for random allies).
        """
        owner_id = str(match_doc.get("owner_account_id") or "")
        realm = str(match_doc.get("realm") or "")
        started_at = int(match_doc.get("started_at") or 0)
        if not owner_id or not realm:
            return []

        cache = exclusive_cache if exclusive_cache is not None else {}
        self_p = next(
            (p for p in (match_doc.get("players") or []) if p.get("is_self") and not p.get("is_bot")),
            None,
        )
        if self_p is None:
            return []
        self_aid = int(self_p.get("account_id") or 0)
        if self_aid <= 0 or self_aid not in self._owner_exclusive_ids_cached(owner_id, realm, cache):
            return []
        self_key = (str(self_p.get("nickname") or "").lower(), int(self_p.get("ship_id") or 0))
        self_clan = str(self_p.get("clan_tag") or "").strip().upper()

        rk = match_roster_key(match_doc)
        friendly_by_key: dict[tuple[str, int], dict[str, Any]] = {}
        for p in match_doc.get("players") or []:
            if p.get("team") == "friendly" and not p.get("is_bot") and not p.get("is_self"):
                friendly_by_key[(str(p.get("nickname") or "").lower(), int(p.get("ship_id") or 0))] = p
        if not friendly_by_key:
            return []

        by_owner: dict[str, list[dict[str, Any]]] = {}
        for sib in siblings:
            if sib.get("id") == match_doc.get("id"):
                continue
            sib_owner = str(sib.get("owner_account_id") or "")
            if not sib_owner or sib_owner == owner_id:
                continue
            if abs(int(sib.get("started_at") or 0) - started_at) > REPLAY_MATCH_TIME_WINDOW_SECONDS:
                continue
            if match_roster_key(sib) != rk:
                continue
            by_owner.setdefault(sib_owner, []).append(sib)

        matched: list[tuple[dict[str, Any], str, bool]] = []
        for sib_owner, owner_docs in by_owner.items():
            owner_docs.sort(key=lambda d: abs(int(d.get("started_at") or 0) - started_at))
            chosen = owner_docs[0]
            if len(owner_docs) > 1:
                d0 = abs(int(owner_docs[0].get("started_at") or 0) - started_at)
                d1 = abs(int(owner_docs[1].get("started_at") or 0) - started_at)
                if d1 <= d0 + 60:
                    continue
            sib_players = chosen.get("players") or []
            sib_self = next(
                (p for p in sib_players if p.get("is_self") and not p.get("is_bot")),
                None,
            )
            if sib_self is None:
                continue
            sib_aid = int(sib_self.get("account_id") or 0)
            if sib_aid <= 0 or sib_aid not in self._owner_exclusive_ids_cached(sib_owner, realm, cache):
                continue
            sib_key = (str(sib_self.get("nickname") or "").lower(), int(sib_self.get("ship_id") or 0))
            my_row_for_sib = friendly_by_key.get(sib_key)
            if my_row_for_sib is None:
                continue
            my_row_aid = int(my_row_for_sib.get("account_id") or 0)
            if my_row_aid > 0 and my_row_aid != sib_aid:
                continue
            # Require mutual same-team agreement: the sibling's match must also list us as a
            # non-self friendly player (defeats forged client `relation` labels).
            sib_row_for_me = next(
                (
                    p
                    for p in sib_players
                    if p.get("team") == "friendly"
                    and not p.get("is_bot")
                    and not p.get("is_self")
                    and (str(p.get("nickname") or "").lower(), int(p.get("ship_id") or 0)) == self_key
                ),
                None,
            )
            if sib_row_for_me is None:
                continue
            sib_row_aid = int(sib_row_for_me.get("account_id") or 0)
            if sib_row_aid > 0 and sib_row_aid != self_aid:
                continue

            sib_clan = str(my_row_for_sib.get("clan_tag") or "").strip().upper()
            is_known_ally = bool(my_row_for_sib.get("is_guildmate")) or bool(
                self_clan and sib_clan and sib_clan == self_clan
            )
            matched.append((chosen, str(sib_self.get("nickname") or ""), is_known_ally))
        return matched

    def compute_pending_teammate_state(
        self,
        match_doc: dict[str, Any],
        *,
        siblings: list[dict[str, Any]] | None = None,
        now: int | None = None,
        exclusive_cache: dict[tuple[str, str], set[int]] | None = None,
    ) -> dict[str, Any]:
        """Compute pending friendly teammate replay count, known-ally names, and wait deadline."""
        empty = {
            "pending_teammate_replays": [],
            "pending_teammate_count": 0,
            "teammate_wait_until": None,
        }
        cov = match_doc.get("coverage") or {}
        if cov.get("result_source") == "replay":
            return empty
        now_ts = int(now if now is not None else time.time())
        started_at = int(match_doc.get("started_at") or 0)
        if started_at <= 0 or now_ts - started_at > TEAMMATE_REPLAY_WAIT_WINDOW_SECONDS:
            return empty
        if siblings is None:
            siblings = self.accounts.list_recent_live_matches(
                str(match_doc.get("realm") or ""),
                since=started_at - REPLAY_MATCH_TIME_WINDOW_SECONDS,
                until=started_at + REPLAY_MATCH_TIME_WINDOW_SECONDS,
            )
        known_names: set[str] = set()
        pending_count = 0
        for sib, nick, is_known_ally in self._friendly_sibling_matches(
            match_doc, siblings, exclusive_cache=exclusive_cache
        ):
            sib_cov = sib.get("coverage") or {}
            if sib_cov.get("result_source") == "replay":
                continue
            if sib_cov.get("local_replay_unavailable"):
                continue
            pending_count += 1
            if is_known_ally and nick:
                known_names.add(nick)
        return {
            "pending_teammate_replays": sorted(known_names, key=str.lower),
            "pending_teammate_count": pending_count,
            "teammate_wait_until": (
                started_at + TEAMMATE_REPLAY_WAIT_WINDOW_SECONDS if pending_count > 0 else None
            ),
        }

    def compute_pending_teammate_replays(
        self,
        match_doc: dict[str, Any],
        *,
        siblings: list[dict[str, Any]] | None = None,
        now: int | None = None,
    ) -> list[str]:
        """Return known-ally nicknames of pending friendly teammates."""
        return list(
            self.compute_pending_teammate_state(match_doc, siblings=siblings, now=now)[
                "pending_teammate_replays"
            ]
        )

    def _compute_teammate_wait_notifications(
        self,
        doc: dict[str, Any],
        *,
        siblings: list[dict[str, Any]] | None = None,
        now_ts: int | None = None,
        skip_match_ids: set[str] | None = None,
        exclusive_cache: dict[tuple[str, str], set[int]] | None = None,
    ) -> list[tuple[str, dict[str, Any]]]:
        """Build lightweight `postgame.teammate_replay_status` WS payloads for waiting teammates."""
        now_val = int(now_ts if now_ts is not None else time.time())
        started_at = int(doc.get("started_at") or 0)
        if started_at <= 0 or now_val - started_at > TEAMMATE_REPLAY_WAIT_WINDOW_SECONDS:
            return []
        cache = exclusive_cache if exclusive_cache is not None else {}
        if siblings is None:
            siblings = self.accounts.list_recent_live_matches(
                str(doc.get("realm") or ""),
                since=started_at - REPLAY_MATCH_TIME_WINDOW_SECONDS,
                until=started_at + REPLAY_MATCH_TIME_WINDOW_SECONDS,
            )
            siblings = [doc if s.get("id") == doc.get("id") else s for s in siblings]
        out: list[tuple[str, dict[str, Any]]] = []
        for sib, _nick, _known in self._friendly_sibling_matches(
            doc, siblings, exclusive_cache=cache
        ):
            sib_id = str(sib.get("id") or "")
            if skip_match_ids and sib_id in skip_match_ids:
                continue
            sib_cov = sib.get("coverage") or {}
            if sib_cov.get("result_source") == "replay" or not sib_cov.get("local_replay_unavailable"):
                continue
            state = self.compute_pending_teammate_state(
                sib, siblings=siblings, now=now_val, exclusive_cache=cache
            )
            out.append(
                (
                    str(sib["owner_account_id"]),
                    {
                        "type": "postgame.teammate_replay_status",
                        "match_id": sib_id,
                        **state,
                    },
                )
            )
        return out

    def hydrate_teammate_replay_status(self, matches: list[dict[str, Any]]) -> None:
        """Attach fresh teammate wait fields for matches with concluded local replay."""
        now_ts = int(time.time())
        by_realm: dict[str, list[dict[str, Any]]] = {}
        for m in matches:
            cov = m.get("coverage") or {}
            if cov.get("result_source") == "replay":
                if any(k in cov for k in _PENDING_TEAMMATE_KEYS):
                    cleaned = dict(cov)
                    for key in _PENDING_TEAMMATE_KEYS:
                        cleaned.pop(key, None)
                    m["coverage"] = cleaned
                continue
            if not cov.get("local_replay_unavailable"):
                continue
            started_at = int(m.get("started_at") or 0)
            if started_at <= 0 or now_ts - started_at > TEAMMATE_REPLAY_WAIT_WINDOW_SECONDS:
                m["coverage"] = {
                    **cov,
                    "pending_teammate_replays": [],
                    "pending_teammate_count": 0,
                    "teammate_wait_until": None,
                }
                continue
            by_realm.setdefault(str(m.get("realm") or ""), []).append(m)

        exclusive_cache: dict[tuple[str, str], set[int]] = {}
        for realm_key, realm_matches in by_realm.items():
            if not realm_key:
                continue
            min_ts = min(int(m.get("started_at") or 0) for m in realm_matches) - REPLAY_MATCH_TIME_WINDOW_SECONDS
            max_ts = max(int(m.get("started_at") or 0) for m in realm_matches) + REPLAY_MATCH_TIME_WINDOW_SECONDS
            siblings = self.accounts.list_recent_live_matches(realm_key, since=min_ts, until=max_ts)
            for m in realm_matches:
                state = self.compute_pending_teammate_state(
                    m, siblings=siblings, now=now_ts, exclusive_cache=exclusive_cache
                )
                m["coverage"] = {**dict(m.get("coverage") or {}), **state}

    def hydrate_ship_xp_baselines(self, match_doc: dict[str, Any]) -> bool:
        """Backfill single-ship `expected_raw_xp` on replay players missing it in stored breakdown.

        Returns True if any replay player is still missing a single-ship XP baseline (so callers
        may schedule background Vortex sampling).
        """
        players = match_doc.get("players") or []
        need_sids: list[int] = []
        for p in players:
            if p.get("post_source") != "replay":
                continue
            bd = p.get("actual_breakdown")
            if not isinstance(bd, dict) or bd.get("expected_raw_xp") is not None:
                continue
            sid = int(p.get("ship_id") or 0)
            if sid > 0:
                need_sids.append(sid)
        if not need_sids:
            return False

        unique_sids = list(dict.fromkeys(need_sids))
        has_any_persisted_xp = any(
            isinstance(p.get("actual_breakdown"), dict) and p["actual_breakdown"].get("expected_raw_xp") is not None
            for p in players
            if p.get("post_source") == "replay"
        )
        ship_raw_xp: dict[int, dict[str, Any]] = {}
        if not has_any_persisted_xp:
            mode = normalize_match_bucket(str(match_doc.get("match_group") or "pvp"))[0] or "pvp"
            rating_baselines = self.repo.get_active_rating_baselines(
                model_version=RATING_V2_MODEL_VERSION, mode=mode
            )
            ship_raw_xp = rating_baselines.get("ship_raw_xp") or {}
        pop_baselines = self.accounts.get_ship_population_baselines(unique_sids)

        still_missing = False
        for p in players:
            if p.get("post_source") != "replay":
                continue
            bd = p.get("actual_breakdown")
            if not isinstance(bd, dict) or bd.get("expected_raw_xp") is not None:
                continue
            sid = int(p.get("ship_id") or 0)
            if sid <= 0:
                continue
            ship_cohort = ship_raw_xp.get(sid) or {}
            exp_xp, exp_src = resolve_ship_expected_raw_xp(
                sid,
                empirical_xp_baselines={
                    "ship_expected_raw_xp": ship_cohort.get("median"),
                    "cohort_samples": ship_cohort.get("sample_battles"),
                    "cohort_is_ship": bool(ship_cohort),
                },
                population_baselines=pop_baselines,
            )
            if exp_xp is not None:
                p["actual_breakdown"] = {
                    **bd,
                    "expected_raw_xp": round(exp_xp, 1),
                    "expected_raw_xp_source": exp_src,
                }
            else:
                still_missing = True
        return still_missing

    def schedule_vortex_xp_sampling(
        self,
        realm: Realm,
        players: list[dict[str, Any]],
        *,
        limit: int = 3,
    ) -> None:
        """Fire-and-forget background Vortex `original_exp` sampling for single-ship XP baselines."""
        if not self.enable_vortex_xp_sampling:
            return
        fetch_fn = getattr(self.wg, "fetch_vortex_account_ships_pvp", None)
        filter_fn = getattr(self.accounts, "filter_unsampled_vortex_accounts", None)
        if fetch_fn is None or filter_fn is None:
            return
        # Prioritize self and friendly squadmates first so active ships get baselines immediately.
        ordered = sorted(
            players,
            key=lambda p: (
                0 if p.get("is_self") else 1 if p.get("team") == "friendly" else 2,
            ),
        )
        account_ids = [
            int(p["account_id"])
            for p in ordered
            if p.get("account_id")
            and int(p["account_id"]) > 0
            and not p.get("is_bot")
            and not p.get("hidden_profile")
        ]
        if not account_ids:
            return
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return

        async def _run() -> None:
            try:
                picked = await asyncio.to_thread(filter_fn, realm, account_ids, limit=limit)
                for aid in picked:
                    samples = await fetch_fn(realm, aid)
                    if samples:
                        await asyncio.to_thread(self.accounts.record_ship_population_samples, samples)
                    await asyncio.to_thread(self.accounts.mark_vortex_accounts_sampled, realm, [aid])
            except Exception as exc:
                logger.debug("Background Vortex XP sampling skipped on {}: {}", realm, type(exc).__name__)

        task = asyncio.create_task(_run(), name=f"vortex-xp-sample-{realm}")
        self._track_bg_task(task)

    async def mark_local_replay_unavailable(
        self,
        *,
        match_id: str,
        owner_account_id: str,
        reason: str = "replay_incomplete_no_results",
        file_name: str | None = None,
    ) -> dict[str, Any]:
        """Persist that this owner's own replay file has no results block and refresh teammate wait state."""
        safe_file = str(file_name or "").strip()[:180] or None

        def _update_tx() -> tuple[dict[str, Any], bool]:
            with self.accounts.db.transaction() as tx:
                doc = self.accounts.get_live_match_for_owner(match_id, owner_account_id, tx=tx)
                if doc is None:
                    raise MatchNotFoundError("match_not_found")
                cov = dict(doc.get("coverage") or {})
                # If this owner's own replay (with personal earnings) is already attached, ignore.
                # If a squadmate's shared replay attached (no own earnings), still persist the flag
                # so the UI hides the personal credits/XP prompt.
                if cov.get("result_source") == "replay" and _has_self_earnings(doc):
                    return doc, False
                changed = (
                    not cov.get("local_replay_unavailable")
                    or cov.get("local_replay_unavailable_reason") != reason
                    or (safe_file is not None and cov.get("local_replay_file_name") != safe_file)
                )
                cov["local_replay_unavailable"] = True
                cov["local_replay_unavailable_reason"] = reason
                if safe_file is not None:
                    cov["local_replay_file_name"] = safe_file
                doc["coverage"] = cov
                if changed:
                    self.accounts.save_live_match(doc, tx=tx)
                return doc, changed

        doc, changed = await asyncio.to_thread(_update_tx)
        if (doc.get("coverage") or {}).get("result_source") == "replay":
            return serialize_match_for_client(doc)

        def _hydrate_and_notify() -> list[tuple[str, dict[str, Any]]]:
            now_ts = int(time.time())
            started_at = int(doc.get("started_at") or 0)
            exclusive_cache: dict[tuple[str, str], set[int]] = {}
            if started_at <= 0 or now_ts - started_at > TEAMMATE_REPLAY_WAIT_WINDOW_SECONDS:
                doc["coverage"] = {
                    **dict(doc.get("coverage") or {}),
                    "pending_teammate_replays": [],
                    "pending_teammate_count": 0,
                    "teammate_wait_until": None,
                }
                return []
            siblings = self.accounts.list_recent_live_matches(
                str(doc.get("realm") or ""),
                since=started_at - REPLAY_MATCH_TIME_WINDOW_SECONDS,
                until=started_at + REPLAY_MATCH_TIME_WINDOW_SECONDS,
            )
            siblings = [doc if s.get("id") == doc.get("id") else s for s in siblings]
            state = self.compute_pending_teammate_state(
                doc, siblings=siblings, now=now_ts, exclusive_cache=exclusive_cache
            )
            doc["coverage"] = {**dict(doc.get("coverage") or {}), **state}
            if not changed:
                return []
            return self._compute_teammate_wait_notifications(
                doc, siblings=siblings, now_ts=now_ts, exclusive_cache=exclusive_cache
            )

        notifications = await asyncio.to_thread(_hydrate_and_notify)
        for target_owner_id, payload in notifications:
            self.events.publish_to_account(target_owner_id, payload)

        return serialize_match_for_client(doc)

    def _check_owner_rematch_ambiguity(
        self,
        latest_doc: dict[str, Any],
        *,
        roster_hash: str,
        header_started_at: int | None,
        tx: Any,
    ) -> None:
        if header_started_at is None:
            return
        candidates = self.accounts.list_recent_live_matches_for_owner(
            latest_doc["owner_account_id"],
            str(latest_doc["realm"]),
            since=header_started_at - REPLAY_MATCH_TIME_WINDOW_SECONDS,
            until=header_started_at + REPLAY_MATCH_TIME_WINDOW_SECONDS,
            tx=tx,
        )
        unattached = [
            c
            for c in candidates
            if c["id"] != latest_doc["id"]
            and match_roster_key(c) == roster_hash
            and not (c.get("coverage") or {}).get("replay_arena_unique_id")
        ]
        if not unattached:
            return
        target_diff = abs(int(latest_doc["started_at"]) - header_started_at)
        for other in unattached:
            other_diff = abs(int(other["started_at"]) - header_started_at)
            if other_diff <= target_diff + 60:
                raise ReplayConflictError("replay_match_ambiguous")

    def _commit_verified_replay_upload_tx(
        self,
        *,
        match_id: str,
        owner_account_id: str,
        roster_hash: str,
        realm: str,
        arena_unique_id: int,
        match_started_at: int,
        game_build: int,
        constants_build: int,
        normalized: dict[str, Any],
        lang: str,
        replay_source: str | None,
        replay_fingerprint: str,
        header_started_at: int | None,
    ) -> tuple[dict[str, Any], dict[str, Any], bool]:
        expected_map = self.repo.get_pr_expected_map()
        ships_meta = self.repo.get_ships_map()
        pop_baselines = self.accounts.get_ship_population_baselines()
        score_rows: list[dict[str, Any]] = []
        with self._replay_score_lock:
            with self.accounts.db.transaction() as tx:
                latest_doc = self.accounts.get_live_match_for_owner(match_id, owner_account_id, tx=tx)
                if latest_doc is None:
                    raise MatchNotFoundError("match_not_found")
                if match_roster_key(latest_doc) != roster_hash:
                    raise ReplayResultsError("roster_mismatch")
                existing_arena = (latest_doc.get("coverage") or {}).get("replay_arena_unique_id")
                if existing_arena and arena_unique_id > 0 and int(existing_arena) != arena_unique_id:
                    raise ReplayConflictError("replay_arena_conflict")
                if arena_unique_id > 0 and self.accounts.owner_has_attached_arena(
                    owner_account_id, realm, arena_unique_id, exclude_match_id=match_id, tx=tx
                ):
                    raise ReplayConflictError("replay_arena_conflict")
                if not existing_arena:
                    self._check_owner_rematch_ambiguity(
                        latest_doc, roster_hash=roster_hash, header_started_at=header_started_at, tx=tx
                    )
                owner_account = self.accounts.get_account_by_id(owner_account_id, tx=tx)
                owner_exclusive_ids = (
                    self.repo.list_exclusive_account_ids(owner_account.binding_owner_id, realm, tx=tx)
                    if owner_account is not None
                    else set()
                )
                if int(normalized["uploader_account_db_id"]) not in owner_exclusive_ids:
                    raise ReplayResultsError("uploader_mismatch")
                merged = self.accounts.merge_and_save_replay_results(
                    roster_hash,
                    realm=realm,
                    arena_unique_id=arena_unique_id,
                    match_started_at=match_started_at,
                    game_build=game_build,
                    constants_build=constants_build,
                    incoming=normalized,
                    merger=merge_results,
                    tx=tx,
                )
                mode = normalize_match_bucket(latest_doc["match_group"])[0] or latest_doc["match_group"]
                rating_baselines = self.repo.get_active_rating_baselines(
                    model_version=RATING_V2_MODEL_VERSION, mode=mode
                )
                replay_players = merged.get("players") or []
                duration_sec = int(merged.get("duration_sec") or 0)
                xp_context = compute_match_xp_context(
                    replay_players, ships_meta=ships_meta, duration_sec=duration_sec
                )
                stored_start = tx.query(
                    "SELECT match_started_at FROM radar_replay_results "
                    "WHERE roster_key = ? AND arena_unique_id = ?",
                    [roster_hash, arena_unique_id],
                )
                score_played_at = (
                    int(stored_start[0]["match_started_at"] or match_started_at)
                    if stored_start
                    else match_started_at
                )
                changed = apply_replay_results(
                    latest_doc,
                    merged,
                    expected_map=expected_map,
                    ships_meta=ships_meta,
                    pop_baselines=pop_baselines,
                    lang=lang,
                    preserve_existing_replay_rows=False,
                    owner_exclusive_account_ids=owner_exclusive_ids,
                    match_xp_context=xp_context,
                    rating_baselines=rating_baselines,
                    score_rows=score_rows,
                    score_played_at=score_played_at,
                    replay_source=replay_source,
                    replay_fingerprint=replay_fingerprint,
                )
                if changed:
                    self.accounts.save_live_match(latest_doc, tx=tx)
            upsert = getattr(self.accounts, "upsert_player_match_scores", None)
            if score_rows and callable(upsert):
                upsert(score_rows)
            return merged, latest_doc, changed

    def _apply_replay_to_match_tx(
        self,
        match_id: str,
        results: dict[str, Any],
        *,
        lang: str,
        shared_key: tuple[str, int] | None,
        preserve_existing_replay_rows: bool,
        is_uploader_doc: bool,
        required_team_ids: set[int] | None = None,
        scoring_cache: dict[str, Any] | None = None,
        replay_source: str | None = None,
        replay_fingerprint: str | None = None,
        strict_arena_conflict: bool = False,
        header_started_at: int | None = None,
        roster_hash: str | None = None,
    ) -> tuple[dict[str, Any], bool] | None:
        """Apply the latest merged replay to the match, then index its public scores."""
        expected_map = self.repo.get_pr_expected_map()
        ships_meta = self.repo.get_ships_map()
        pop_baselines = self.accounts.get_ship_population_baselines()
        cache = scoring_cache if scoring_cache is not None else {}
        baseline_cache = cache.setdefault("baselines", {})
        score_rows: list[dict[str, Any]] = []
        # Score upserts own their transaction. Keep them ordered with replay application.
        with self._replay_score_lock:
            with self.accounts.db.transaction() as tx:
                latest_doc = self.accounts.get_live_match_internal(match_id, tx=tx)
                if latest_doc is None:
                    return None
                effective_results = results
                score_played_at = int(latest_doc["started_at"])
                if shared_key is not None:
                    latest_stored = self.accounts.get_replay_results(shared_key[0], shared_key[1], tx=tx)
                    if latest_stored is not None:
                        effective_results = latest_stored
                    if is_uploader_doc:
                        stored_start = tx.query(
                            "SELECT match_started_at FROM radar_replay_results "
                            "WHERE roster_key = ? AND arena_unique_id = ?",
                            list(shared_key),
                        )
                        if stored_start:
                            score_played_at = int(stored_start[0]["match_started_at"] or score_played_at)
                owner_account = self.accounts.get_account_by_id(latest_doc["owner_account_id"], tx=tx)
                owner_exclusive_ids = (
                    self.repo.list_exclusive_account_ids(
                        owner_account.binding_owner_id, str(latest_doc["realm"]), tx=tx
                    )
                    if owner_account is not None
                    else set()
                )
                if not is_uploader_doc:
                    allowed_teams = (
                        required_team_ids
                        if required_team_ids is not None
                        else _allowed_uploader_team_ids(effective_results)
                    )
                    owner_teams = _owner_replay_team_ids(effective_results, owner_exclusive_ids)
                    if not (owner_teams & allowed_teams):
                        return latest_doc, False
                arena_uid = int(effective_results.get("arena_unique_id") or 0)
                existing_arena = (latest_doc.get("coverage") or {}).get("replay_arena_unique_id")
                if existing_arena and arena_uid > 0 and int(existing_arena) != arena_uid:
                    if strict_arena_conflict:
                        raise ReplayConflictError("replay_arena_conflict")
                    if not is_uploader_doc:
                        return latest_doc, False
                if strict_arena_conflict and arena_uid > 0 and self.accounts.owner_has_attached_arena(
                    latest_doc["owner_account_id"],
                    str(latest_doc["realm"]),
                    arena_uid,
                    exclude_match_id=match_id,
                    tx=tx,
                ):
                    raise ReplayConflictError("replay_arena_conflict")
                if is_uploader_doc and not existing_arena and roster_hash is not None:
                    self._check_owner_rematch_ambiguity(
                        latest_doc, roster_hash=roster_hash, header_started_at=header_started_at, tx=tx
                    )
                mode = normalize_match_bucket(latest_doc["match_group"])[0] or latest_doc["match_group"]
                if mode not in baseline_cache:
                    baseline_cache[mode] = self.repo.get_active_rating_baselines(
                        model_version=RATING_V2_MODEL_VERSION, mode=mode
                    )
                replay_players = effective_results.get("players") or []
                duration_sec = int(effective_results.get("duration_sec") or 0)
                if cache.get("players") != replay_players or cache.get("duration_sec") != duration_sec:
                    cache.update(
                        players=replay_players,
                        duration_sec=duration_sec,
                        xp_context=compute_match_xp_context(
                            replay_players, ships_meta=ships_meta, duration_sec=duration_sec
                        ),
                    )
                changed = apply_replay_results(
                    latest_doc,
                    effective_results,
                    expected_map=expected_map,
                    ships_meta=ships_meta,
                    pop_baselines=pop_baselines,
                    lang=lang,
                    preserve_existing_replay_rows=preserve_existing_replay_rows,
                    owner_exclusive_account_ids=owner_exclusive_ids,
                    match_xp_context=cache["xp_context"],
                    rating_baselines=baseline_cache[mode],
                    score_rows=score_rows if shared_key is not None and is_uploader_doc else None,
                    score_played_at=score_played_at,
                    replay_source=replay_source,
                    replay_fingerprint=replay_fingerprint,
                )
                if changed:
                    self.accounts.save_live_match(latest_doc, tx=tx)
            upsert = getattr(self.accounts, "upsert_player_match_scores", None)
            if score_rows and callable(upsert):
                upsert(score_rows)
            return latest_doc, changed

    def _apply_and_publish(
        self,
        match_doc: dict[str, Any],
        results: dict[str, Any],
        *,
        lang: str,
        shared_key: tuple[str, int] | None = None,
        required_team_ids: set[int] | None = None,
    ) -> bool:
        res = self._apply_replay_to_match_tx(
            match_doc["id"],
            results,
            lang=lang,
            shared_key=shared_key,
            preserve_existing_replay_rows=False,
            is_uploader_doc=False,
            required_team_ids=required_team_ids,
        )
        if res is None:
            return False
        saved_doc, changed = res
        if changed:
            self.events.publish_to_account(
                saved_doc["owner_account_id"],
                {"type": "postgame.updated", "match": serialize_match_for_client(saved_doc)},
            )
        return changed

    def trigger_postgame_check(self, match_id: str, owner_account_id: str, *, lang: str = "zh") -> bool:
        """Enqueue an immediate post-game check (never multiplies existing recurring retry chains).

        Also supports manual rescue of recent (<24h) `partial` matches that still have `unresolved`
        players with saved pre-match snapshots, scheduling a bounded recurring rescue chain so the
        match always closes back out cleanly at its deadline.
        """
        if self.repo.dbm.postgame_queue is None:
            return False
        now = int(time.time())
        reopened_doc: dict[str, Any] | None = None
        with self.accounts.db.transaction() as tx:
            match_doc = self.accounts.get_live_match_for_owner(match_id, owner_account_id, tx=tx)
            if match_doc is None:
                return False
            if (match_doc.get("coverage") or {}).get("result_source") == "replay":
                return False
            status = match_doc.get("status")
            if status == "partial":
                created_at = int(match_doc.get("created_at") or now)
                if now - created_at > 86400:
                    return False
                reset_any = False
                for p in match_doc.get("players") or []:
                    if (
                        p.get("post_status") == "unresolved"
                        and p.get("post_source") != "replay"
                        and p.get("pre_ship_snapshot") is not None
                    ):
                        p["post_status"] = "pending"
                        reset_any = True
                if not reset_any:
                    return False
                match_doc["status"] = "post_pending"
                # Preserve original ended_at; extend only the retry deadline for this bounded rescue window.
                match_doc["deadline_at"] = now + 300
                match_doc["coverage"] = _preserve_replay_coverage(
                    _compute_coverage(match_doc["players"], unsupported_mode=False),
                    match_doc.get("coverage"),
                )
                self.accounts.save_live_match(match_doc, tx=tx)
                self.repo.dbm.postgame_queue.enqueue(
                    {
                        "type": "poll_postgame",
                        "match_id": match_id,
                        "attempt": 1,
                        "lang": lang,
                        "single_shot": False,
                    },
                    tx=tx,
                    delay=1.5,
                )
                reopened_doc = match_doc
            elif status == "post_pending":
                self.repo.dbm.postgame_queue.enqueue(
                    {
                        "type": "poll_postgame",
                        "match_id": match_id,
                        "attempt": 0,
                        "lang": lang,
                        "single_shot": True,
                    },
                    tx=tx,
                    delay=1.5,
                )
                return True
            else:
                # Reject "live" (Stage 2 still hydrating snapshots), "completed", and "unsupported_mode".
                return False

        if reopened_doc is not None:
            if (reopened_doc.get("coverage") or {}).get("local_replay_unavailable"):
                self.hydrate_teammate_replay_status([reopened_doc])
            self.events.publish_to_account(
                reopened_doc["owner_account_id"],
                {"type": "postgame.updated", "match": serialize_match_for_client(reopened_doc)},
            )
            return True
        return False

    async def process_postgame_poll(
        self,
        match_id: str,
        *,
        attempt: int = 0,
        lang: str = "zh",
        single_shot: bool = False,
    ) -> bool:
        """Check WG API for newly finished players and compute honest post-game diffs & 0-10 ratings.

        Returns True if the match reached a terminal state (completed/partial), False if it should
        continue polling until `deadline_at`.
        """
        match_doc = self.accounts.get_live_match_internal(match_id)
        if match_doc is None or match_doc.get("status") in ("completed", "partial", "unsupported_mode"):
            return True
        if (match_doc.get("coverage") or {}).get("result_source") != "replay":
            rk = match_roster_key(match_doc)
            candidates = self.accounts.list_replay_results_for_roster(
                rk,
                started_at=int(match_doc["started_at"]),
                window_seconds=REPLAY_MATCH_TIME_WINDOW_SECONDS,
            )
            if len(candidates) == 1:
                chosen = candidates[0]
                allowed_teams = _allowed_uploader_team_ids(chosen)
                if allowed_teams and self._apply_and_publish(
                    match_doc,
                    chosen,
                    lang=lang,
                    shared_key=(rk, int(chosen.get("arena_unique_id") or 0)),
                    required_team_ids=allowed_teams,
                ):
                    return True
        if match_doc.get("status") == "live":
            return False

        realm: Realm = match_doc["realm"]  # type: ignore[assignment]
        stats_bucket, mode_extra = normalize_match_bucket(match_doc["match_group"])
        if stats_bucket is None or not self.wg.application_id:
            return True

        now = int(time.time())
        started_at = int(match_doc["started_at"])
        deadline_at = int(match_doc.get("deadline_at") or (started_at + POSTGAME_HORIZON_SECONDS))
        players = match_doc["players"]
        updated_keys: set[tuple[str, str, int]] = set()

        # Any human still pending without a pre-match snapshot cannot be diffed; resolve honestly
        # (unless an active Stage-2 retry task is still hydrating this player before deadline).
        has_active_retry = self._retry_generations.get(match_id) is not None and now < deadline_at
        for p in players:
            if (
                p.get("post_status") == "pending"
                and not p.get("is_bot")
                and not p.get("hidden_profile")
                and (not p.get("account_id") or p.get("pre_ship_snapshot") is None)
                and not (has_active_retry and p.get("stats_status") == "retrying")
            ):
                p["post_status"] = "unresolved"
                updated_keys.add(_player_match_key(p))

        pending_players = [
            p
            for p in players
            if p.get("post_status") == "pending"
            and not p.get("is_bot")
            and not p.get("hidden_profile")
            and p.get("account_id")
            and p.get("pre_ship_snapshot") is not None
        ]

        # Only call WG API while there are pending players and the match deadline hasn't expired.
        if pending_players and now < deadline_at:
            # 1 batch call to /account/info/ to detect which players' last_battle_time advanced!
            aids = [int(p["account_id"]) for p in pending_players]
            try:
                info_batch = await self.wg.get_accounts_info_batch(
                    realm,
                    aids,
                    fields="account_id,last_battle_time,hidden_profile,statistics.pvp.battles",
                    priority=PRIORITY_POSTGAME,
                )
            except Exception as exc:
                logger.warning("Post-game batch /account/info failed for match {}: {}", match_id[:8], exc)
                info_batch = {}

            expected_map = self.repo.get_pr_expected_map()
            ships_meta = self.repo.get_ships_map()
            pop_baselines = self.accounts.get_ship_population_baselines()
            api_has_carriers = roster_has_carriers(
                [str(pp.get("ship_type") or "") or None for pp in (match_doc.get("players") or [])]
            )

            # Attribution upper bound: WG last_battle_time is battle start time (~started_at + 28..80s).
            # Any battle starting >5 min after started_at belongs to a later match (prevents rescue misattribution).
            max_valid_lbt = started_at + 300

            for p in pending_players:
                aid = int(p["account_id"])
                info = info_batch.get(aid)
                if not info:
                    continue
                if info.get("hidden_profile"):
                    p["hidden_profile"] = True
                    p["post_status"] = "hidden"
                    p["predicted_rating"] = None
                    p["predicted_tier"] = "hidden"
                    p["predicted_confidence"] = "hidden"
                    purge = getattr(self.accounts, "delete_player_match_scores", None)
                    if callable(purge):
                        purge(realm, aid)
                    updated_keys.add(_player_match_key(p))
                    continue

                cur_lbt = int(info.get("last_battle_time") or 0)
                pre_lbt = int(p.get("last_battle_time") or 0)
                if cur_lbt <= pre_lbt or cur_lbt < (started_at - 60):
                    continue
                if cur_lbt > max_valid_lbt:
                    p["post_status"] = "unresolved"
                    updated_keys.add(_player_match_key(p))
                    continue

                # Player finished a battle! Query ONLY this player's single ship_id (bypassing cache!)
                sid = int(p["ship_id"])
                try:
                    entries = await self.wg.get_account_ships_stats(
                        realm,
                        aid,
                        ship_id=sid,
                        extra=mode_extra,
                        priority=PRIORITY_POSTGAME,
                        bypass_cache=True,
                    )
                except Exception as exc:
                    logger.debug("Post-game single-ship fetch failed for {}:{}: {}", realm, aid, exc)
                    continue

                if not entries:
                    continue
                if is_ranked(match_doc["match_group"]):
                    complete = _ranked_bucket(entries[0])
                    if complete is None:
                        continue  # some counters are missing: keep pending and ask again
                    cur_bucket = complete
                else:
                    cur_bucket = extract_mode_bucket(entries[0], stats_bucket)
                pre_bucket = p["pre_ship_snapshot"]
                b_delta = int(cur_bucket["battles"]) - int(pre_bucket.get("battles") or 0)
                if b_delta <= 0:
                    # WG ships/stats still lagging behind account/info last_battle_time; keep pending!
                    continue

                wins_d = max(0, cur_bucket["wins"] - int(pre_bucket.get("wins") or 0))
                surv_d = max(0, cur_bucket["survived_battles"] - int(pre_bucket.get("survived_battles") or 0))
                dmg_d = max(0, cur_bucket["damage_dealt"] - int(pre_bucket.get("damage_dealt") or 0))
                frags_d = max(0, cur_bucket["frags"] - int(pre_bucket.get("frags") or 0))
                xp_d = max(0, cur_bucket["xp"] - int(pre_bucket.get("xp") or 0))
                spot_d = max(0, cur_bucket["damage_scouting"] - int(pre_bucket.get("damage_scouting") or 0))
                pot_d = max(
                    0,
                    (cur_bucket["art_agro"] + cur_bucket["torpedo_agro"])
                    - (int(pre_bucket.get("art_agro") or 0) + int(pre_bucket.get("torpedo_agro") or 0)),
                )
                planes_d = max(0, cur_bucket["planes_killed"] - int(pre_bucket.get("planes_killed") or 0))

                # Require positive, consistent same-mode evidence for `exact`!
                if stats_bucket == "pvp":
                    cur_acct_battles = int(((info.get("statistics") or {}).get("pvp") or {}).get("battles") or 0)
                    pre_acct_battles = int(p.get("pre_account_battles") or 0)
                    acct_delta = cur_acct_battles - pre_acct_battles
                    is_exact = b_delta == 1 and pre_acct_battles > 0 and acct_delta == 1
                else:
                    is_exact = b_delta == 1

                status = "exact" if is_exact else "diluted"

                wg_obj = {
                    field: max(0, cur_bucket[field] - pre_bucket[field]) / b_delta
                    for field in ("capture_points", "dropped_capture_points")
                    if field in cur_bucket and field in pre_bucket
                }
                rated = rate_actual_match_v2(
                    post_source="wg_api",
                    survived=bool(surv_d) if b_delta == 1 else None,
                    ship_id=sid,
                    tier=int(p.get("ship_tier") or 0),
                    ship_type=str(p.get("ship_type") or ""),
                    battles_delta=b_delta,
                    wins_delta=wins_d,
                    damage_delta=dmg_d,
                    frags_delta=frags_d,
                    spotting_delta=spot_d,
                    potential_delta=pot_d,
                    planes_delta=planes_d,
                    attribution_status=status,
                    predicted_rating=p.get("predicted_rating"),
                    expected_map=expected_map,
                    ships_meta=ships_meta,
                    population_baselines=pop_baselines,
                    match_has_carriers=api_has_carriers if status == "exact" else None,
                    ranked=is_ranked(match_doc["match_group"]),
                    **wg_obj,
                )

                p["post_source"] = "wg_api"
                p["actual_base_xp"] = None
                p["actual_raw_xp"] = None
                p["post_status"] = status
                p["actual_battles_delta"] = b_delta
                p["actual_damage"] = int(round(dmg_d / b_delta))
                p["actual_frags"] = round(frags_d / b_delta, 2) if b_delta > 1 else frags_d
                p["actual_xp"] = int(round(xp_d / b_delta))
                p["actual_spotting"] = int(round(spot_d / b_delta))
                p["actual_potential"] = int(round(pot_d / b_delta))
                p["actual_planes"] = round(planes_d / b_delta, 1) if b_delta > 1 else planes_d
                p["actual_survived"] = bool(surv_d > 0) if b_delta == 1 else None
                p["actual_win"] = bool(wins_d > 0) if b_delta == 1 else None
                if "capture_points" in wg_obj:
                    p["actual_capture_points"] = int(round(wg_obj["capture_points"]))
                if "dropped_capture_points" in wg_obj:
                    p["actual_dropped_capture_points"] = int(round(wg_obj["dropped_capture_points"]))
                p.update({field: rated[key] for field, key in _ACTUAL_RATING_FIELDS.items()})
                updated_keys.add(_player_match_key(p))

        saved_doc, published, is_terminal = await asyncio.to_thread(
            self._merge_postgame_and_save,
            match_id,
            players,
            updated_keys,
            now=now,
            deadline_at=deadline_at,
            lang=lang,
        )
        if saved_doc is not None and published:
            upsert = getattr(self.accounts, "upsert_player_match_scores", None)
            if callable(upsert):
                api_score_rows = [
                    {
                        "realm": realm,
                        "roster_key": match_roster_key(saved_doc),
                        "arena_unique_id": 0,
                        "account_id": int(sp["account_id"]),
                        "model_version": RATING_V2_MODEL_VERSION,
                        "played_at": int(saved_doc["started_at"]),
                        "ship_id": int(sp["ship_id"]),
                        "ship_type": str(sp.get("ship_type") or ""),
                        "tier": int(sp.get("ship_tier") or 0),
                        "mode": stats_bucket,
                        "signal_tier": "api_exact",
                        "actual_raw_xp": None,
                        "actual_base_xp": None,
                        "actual_impact_pr": sp.get("actual_impact_pr"),
                        "actual_classic_pr": sp.get("actual_classic_pr"),
                        "actual_rating_v2": sp.get("actual_rating"),
                        "lobby_median_raw_xp": None,
                        "short_game": False,
                        "is_afk": False,
                        "snapshot_id": None,
                    }
                    for sp in saved_doc.get("players") or []
                    if _player_match_key(sp) in updated_keys
                    and sp.get("post_source") == "wg_api"
                    and sp.get("post_status") == "exact"
                    and sp.get("signal_tier") == "api_exact"
                    and not sp.get("hidden_profile")
                    and not sp.get("is_bot")
                    and sp.get("account_id")
                    and sp.get("actual_impact_pr") is not None
                ]
                if api_score_rows:
                    await asyncio.to_thread(upsert, api_score_rows)
            if (saved_doc.get("coverage") or {}).get("local_replay_unavailable") and (
                saved_doc.get("coverage") or {}
            ).get("result_source") != "replay":
                await asyncio.to_thread(self.hydrate_teammate_replay_status, [saved_doc])
            self.events.publish_to_account(
                saved_doc["owner_account_id"],
                {"type": "postgame.updated", "match": serialize_match_for_client(saved_doc)},
            )

        if is_terminal or single_shot:
            return True

        # Re-enqueue next recurring attempt driven strictly by deadline_at
        if self.repo.dbm.postgame_queue is not None:
            next_delay = POSTGAME_POLL_DELAYS[min(attempt + 1, len(POSTGAME_POLL_DELAYS) - 1)]
            remaining_s = max(5, deadline_at - int(time.time()))
            self.repo.dbm.postgame_queue.enqueue(
                {"type": "poll_postgame", "match_id": match_id, "attempt": attempt + 1, "lang": lang, "single_shot": False},
                delay=float(min(next_delay, remaining_s)),
            )
        return False

    def _merge_postgame_and_save(
        self,
        match_id: str,
        polled_players: list[dict[str, Any]],
        updated_keys: set[tuple[str, str, int]],
        *,
        now: int,
        deadline_at: int,
        lang: str,
    ) -> tuple[dict[str, Any] | None, bool, bool]:
        """Re-read latest match in a write transaction and merge WG poll diffs without clobbering replay rows."""
        players_by_key = {_player_match_key(p): p for p in polled_players}
        with self.accounts.db.transaction() as tx:
            latest = self.accounts.get_live_match_internal(match_id, tx=tx)
            if latest is None:
                return None, False, True

            latest_players = latest.get("players") or []
            old_cov = latest.get("coverage") or {}
            latest_has_replay = old_cov.get("result_source") == "replay" or any(
                lp.get("post_source") == "replay" for lp in latest_players
            )

            merged_any = False
            for lp in latest_players:
                pk = _player_match_key(lp)
                if pk not in updated_keys:
                    continue
                if lp.get("post_source") == "replay":
                    continue
                if lp.get("post_status") != "pending":
                    continue
                src = players_by_key.get(pk)
                if src is None:
                    continue
                for field in _WG_POSTGAME_FIELDS:
                    if field in src:
                        lp[field] = src[field]
                if src.get("post_source") == "wg_api":
                    latest["rating_model_version"] = RATING_V2_MODEL_VERSION
                merged_any = True

            if latest_has_replay and not merged_any and latest.get("status") in ("completed", "partial"):
                return latest, False, True

            remaining = [p for p in latest_players if p.get("post_status") == "pending"]
            expired = now >= deadline_at

            if not latest_has_replay or latest.get("outcome") in (None, "unknown"):
                # Infer outcome using account-deduplicated quorum + majority vote with positive winner evidence,
                # so a single lagged player or a draw (all actual_win=False) never produces a false win/loss.
                f_roster_aids: set[int] = set()
                e_roster_aids: set[int] = set()
                for p in latest_players:
                    aid_raw = p.get("account_id")
                    if p.get("is_bot") or p.get("hidden_profile") or not aid_raw:
                        continue
                    aid_int = int(aid_raw)
                    if p.get("team") == "friendly":
                        f_roster_aids.add(aid_int)
                    elif p.get("team") == "enemy":
                        e_roster_aids.add(aid_int)

                # Exclude any account appearing on BOTH teams in the roster before tallying votes or quorum.
                conflict_aids = f_roster_aids & e_roster_aids
                public_aids = (f_roster_aids | e_roster_aids) - conflict_aids

                f_votes_by_aid: dict[int, bool] = {}
                e_votes_by_aid: dict[int, bool] = {}
                self_exact_win: bool | None = None
                for p in latest_players:
                    aid_raw = p.get("account_id")
                    if p.get("is_bot") or p.get("hidden_profile") or not aid_raw:
                        continue
                    aid_int = int(aid_raw)
                    if aid_int in conflict_aids:
                        continue
                    if p.get("post_status") == "exact" and p.get("actual_win") is not None:
                        won = bool(p["actual_win"])
                        if p.get("is_self"):
                            self_exact_win = won
                        if p.get("team") == "friendly":
                            f_votes_by_aid.setdefault(aid_int, won)
                        elif p.get("team") == "enemy":
                            e_votes_by_aid.setdefault(aid_int, won)

                f_wins = list(f_votes_by_aid.values())
                e_wins = list(e_votes_by_aid.values())
                total_public = len(public_aids)
                total_exact_votes = len(f_wins) + len(e_wins)
                quorum = min(3, max(1, total_public))
                can_infer = (not remaining) or expired or (total_exact_votes >= quorum)

                if not can_infer or total_exact_votes == 0:
                    latest["outcome"] = "unknown"
                elif f_wins and e_wins and not any(f_wins) and not any(e_wins):
                    latest["outcome"] = "draw"
                else:
                    win_votes = sum(1 for w in f_wins if w) + sum(1 for w in e_wins if not w)
                    loss_votes = sum(1 for w in f_wins if not w) + sum(1 for w in e_wins if w)
                    # Require positive winner evidence (any(f_wins) for win, any(e_wins) for loss)
                    # so a draw where only one side reported actual_win=False cannot flip to win/loss.
                    if win_votes > loss_votes and any(f_wins) and (win_votes >= 2 * loss_votes or self_exact_win is True):
                        latest["outcome"] = "win"
                    elif loss_votes > win_votes and any(e_wins) and (loss_votes >= 2 * win_votes or self_exact_win is False):
                        latest["outcome"] = "loss"
                    else:
                        latest["outcome"] = "unknown"

            if not remaining:
                has_unresolved = any(p.get("post_status") == "unresolved" for p in latest_players)
                latest["status"] = "partial" if has_unresolved else "completed"
                latest["ended_at"] = latest.get("ended_at") or now
            elif expired:
                for p in remaining:
                    if p.get("post_source") != "replay":
                        p["post_status"] = "unresolved"
                        merged_any = True
                latest["status"] = "partial"
                latest["ended_at"] = latest.get("ended_at") or now

            if _finalize_retrying_players_if_terminal(latest):
                merged_any = True

            should_save = merged_any or latest.get("status") in ("completed", "partial")
            if should_save:
                self_clan = next((p.get("clan_tag") for p in latest_players if p.get("is_self")), None)
                _apply_highlights(latest_players, self_clan)
                new_cov = _compute_coverage(latest_players, unsupported_mode=False)
                latest["coverage"] = _preserve_replay_coverage(new_cov, old_cov)
                latest["summary"] = _build_match_summary(latest, latest_players, lang=lang, finished=True)
                self.accounts.save_live_match(latest, tx=tx)

            is_terminal = latest.get("status") in ("completed", "partial") or latest_has_replay
            return latest, should_save, is_terminal


def apply_replay_results(
    match_doc: dict[str, Any],
    results: dict[str, Any],
    *,
    expected_map: dict[int, Any],
    ships_meta: dict[int, ShipMeta],
    pop_baselines: dict[int, dict[str, float]] | None,
    lang: str = "zh",
    preserve_existing_replay_rows: bool = False,
    owner_exclusive_account_ids: set[int] | None = None,
    match_xp_context: dict[str, Any] | None = None,
    rating_baselines: dict[str, Any] | None = None,
    score_rows: list[dict[str, Any]] | None = None,
    score_played_at: int | None = None,
    replay_source: str | None = None,
    replay_fingerprint: str | None = None,
) -> bool:
    """Overwrite matched players' post-game numbers with exact replay values (in place).

    When `preserve_existing_replay_rows` is True (unverified/unbound uploader), never overwrites
    rows or match-level replay results already populated by another upload.
    Private earnings are attached only for players on the replay `team_id` of a WG account
    exclusively bound to the match doc's owner.
    Returns True if `match_doc` was modified (idempotent no-ops return False).
    """
    old_cov = dict(match_doc.get("coverage") or {})
    if preserve_existing_replay_rows and old_cov.get("result_source") == "replay":
        return False

    before_snapshot = (
        match_doc.get("status"),
        match_doc.get("outcome"),
        old_cov.get("result_source"),
        old_cov.get("replay_arena_unique_id"),
        [dict(p) for p in match_doc.get("players") or []],
    )

    replay_players = results.get("players") or []
    rows = {(str(r["name"]).lower(), int(r["ship_id"])): r for r in replay_players}
    duration_sec = int(results.get("duration_sec") or 0)
    context = dict(
        match_xp_context
        if match_xp_context is not None
        else compute_match_xp_context(replay_players, ships_meta=ships_meta, duration_sec=duration_sec)
    )
    xp_verified = verify_results_xp_multiplier(results)
    if xp_verified is not None:
        context["xp_verified"] = xp_verified
    baselines = rating_baselines or {}
    has_carriers = roster_has_carriers(
        [
            (ships_meta.get(int(r.get("ship_id") or 0)).ship_type if ships_meta and ships_meta.get(int(r.get("ship_id") or 0)) else None)
            for r in replay_players
        ]
    )
    arena_uid = int(results.get("arena_unique_id") or 0)
    score_identity = {}
    if score_rows is not None:
        match_group = match_doc["match_group"]
        score_identity = {
            "realm": match_doc["realm"],
            "roster_key": match_roster_key(match_doc),
            "arena_unique_id": arena_uid,
            "model_version": RATING_V2_MODEL_VERSION,
            "played_at": score_played_at if score_played_at is not None else match_doc["started_at"],
            "mode": normalize_match_bucket(match_group)[0] or match_group,
            "lobby_median_raw_xp": context["lobby_median_raw_xp"],
            "short_game": context["short_game"],
            "snapshot_id": baselines.get("snapshot_id"),
        }
    seen_accounts: set[int] = set()
    private = results.get("private") or {}
    winner = results.get("winner_team_id")
    players = match_doc.get("players") or []

    verified_owner_team_ids = _owner_replay_team_ids(results, owner_exclusive_account_ids)
    # Require a single unambiguous team perspective before projecting private earnings.
    single_verified_team_id = (
        next(iter(verified_owner_team_ids)) if len(verified_owner_team_ids) == 1 else None
    )
    self_row = next(
        (rows.get((str(p.get("nickname") or "").lower(), int(p.get("ship_id") or 0))) for p in players if p.get("is_self")),
        None,
    )
    updated_any = False
    for p in players:
        if preserve_existing_replay_rows and p.get("post_source") == "replay":
            continue
        row = rows.get((str(p.get("nickname") or "").lower(), int(p.get("ship_id") or 0)))
        if row is None:
            # No replay row backs this player: never keep (possibly stale) self-only economics.
            for k in _SELF_ONLY_EARNING_KEYS:
                p.pop(k, None)
            continue
        won = winner is not None and winner >= 0 and int(row["team_id"]) == int(winner)
        hidden = bool(p.get("hidden_profile") or p.get("is_hidden") or row.get("is_hidden"))
        sid = int(row["ship_id"])
        aid = int(row["account_db_id"])
        tier = int(p.get("ship_tier") or 0)
        ship_type = str(p.get("ship_type") or "")
        capture = row.get("cp_capture_points")
        if capture is None or capture <= 0:
            capture = row.get("capture_points")
        dropped = row.get("cp_dropped_points")
        if dropped is None or dropped <= 0:
            dropped = row.get("dropped_capture_points")
        is_afk = is_afk_replay_row(row)
        ship_cohort = baselines.get("ship_raw_xp", {}).get(sid)
        cohort = (
            ship_cohort
            or baselines.get("class_tier_raw_xp", {}).get((ship_type, tier))
            or {}
        )
        rated = rate_actual_match_v2(
            ship_id=sid,
            tier=tier,
            ship_type=ship_type,
            post_source="replay",
            raw_xp=row.get("raw_xp"),
            base_xp=row.get("xp"),
            capture_points=capture,
            dropped_capture_points=dropped,
            life_time_sec=row.get("life_time_sec"),
            duration_sec=duration_sec,
            survived=row.get("survived"),
            team_damage=int(row.get("team_damage") or 0),
            match_xp_context=context,
            empirical_xp_baselines={
                "k_class": baselines.get("k_class", {}).get(ship_type),
                "ship_expected_raw_xp": cohort.get("median"),
                "cohort_samples": cohort.get("sample_battles"),
                "cohort_is_ship": bool(ship_cohort),
            },
            is_afk=is_afk,
            base_xp_team_rank=context["team_rank_by_account"].get(aid),
            base_xp_match_rank=context["match_rank_by_account"].get(aid),
            team_median_raw_xp=context["team_medians_raw_xp"].get(str(row["team_id"])),
            battles_delta=1,
            wins_delta=1 if won else 0,
            damage_delta=int(row["damage"]),
            frags_delta=int(row["frags"]),
            spotting_delta=int(row["spotting"]),
            potential_delta=int(row["potential"]),
            planes_delta=int(row["planes"]),
            attribution_status="exact",
            predicted_rating=None if hidden else p.get("predicted_rating"),
            expected_map=expected_map,
            ships_meta=ships_meta,
            population_baselines=pop_baselines,
            match_has_carriers=has_carriers,
            ranked=is_ranked(match_doc.get("match_group")),
        )
        same_team = single_verified_team_id is not None and int(row["team_id"]) == single_verified_team_id
        earn = (private.get(str(row["account_db_id"])) or {}) if same_team else {}
        if p.get("account_id") is None and aid > 0:
            p["account_id"] = aid
        if not p.get("clan_tag") and row.get("clan_tag"):
            p["clan_tag"] = str(row["clan_tag"])
        if row.get("is_hidden"):
            p["hidden_profile"] = True
        p.update(
            {
                "post_status": "exact",
                "post_source": "replay",
                "actual_battles_delta": 1,
                "actual_damage": int(row["damage"]),
                "actual_frags": int(row["frags"]),
                "actual_xp": int(row["xp"]),
                "actual_spotting": int(row["spotting"]),
                "actual_potential": int(row["potential"]),
                "actual_planes": int(row["planes"]),
                "actual_survived": bool(row["survived"]),
                "actual_win": won if winner is not None and winner >= 0 else None,
                **{field: rated[key] for field, key in _ACTUAL_RATING_FIELDS.items()},
                "actual_base_xp": row.get("xp"),
                "actual_raw_xp": row.get("raw_xp"),
                "actual_damage_received": int(row.get("damage_received") or 0),
                "actual_life_time_sec": int(row.get("life_time_sec") or 0),
                "actual_max_health": row.get("max_health"),
                "actual_damage_breakdown": dict(row.get("damage_breakdown") or {}),
                "actual_shots_main": int(row.get("shots_main") or 0),
                "actual_hits_main": int(row.get("hits_main") or 0),
                "actual_shots_torpedo": int(row.get("shots_torpedo") or 0),
                "actual_hits_torpedo": int(row.get("hits_torpedo") or 0),
                "actual_capture_points": round(capture or 0),
                "actual_dropped_capture_points": round(dropped or 0),
                "actual_ribbons": dict(row.get("ribbons") or {}),
                "actual_received_damage_breakdown": dict(row.get("received_damage_breakdown") or {}),
                "actual_healed_hp_min": row.get("healed_hp_min"),
                "division_size": division_size(replay_players, aid),
            }
        )
        if same_team:
            if earn.get("xp") is not None or "earned_xp" not in p:
                p["earned_xp"] = earn.get("xp")
            if earn.get("credits") is not None or "earned_credits" not in p:
                p["earned_credits"] = earn.get("credits")
        else:
            p.pop("earned_xp", None)
            p.pop("earned_credits", None)
        # Detailed economics (premium type, boosters, free XP) stay with the owner's own ship only:
        # the row must be marked self AND its replay account must be exclusively bound to the owner.
        for k in _SELF_ONLY_EARNING_KEYS:
            p.pop(k, None)
        if (
            same_team
            and p.get("is_self")
            and owner_exclusive_account_ids
            and aid in owner_exclusive_account_ids
            and isinstance(earn.get("breakdown"), dict)
        ):
            p["earned_breakdown"] = earn["breakdown"]
            p["earned_free_xp"] = earn.get("free_xp")
        if (
            score_rows is not None and not hidden and not p.get("is_bot")
            and aid > 0 and aid not in seen_accounts and p.get("account_id") in (None, aid)
        ):
            seen_accounts.add(aid)
            score_rows.append({
                **score_identity,
                "account_id": aid,
                "ship_id": sid,
                "ship_type": ship_type,
                "tier": tier,
                "signal_tier": p["signal_tier"],
                "actual_base_xp": p["actual_base_xp"],
                "actual_raw_xp": p["actual_raw_xp"],
                "actual_classic_pr": p["actual_classic_pr"],
                "actual_impact_pr": p["actual_impact_pr"],
                "actual_rating_v2": p["actual_rating"],
                "is_afk": is_afk,
            })
        updated_any = True

    if preserve_existing_replay_rows and not updated_any:
        return False

    if winner is None or winner < 0:
        match_doc["outcome"] = "draw" if winner is not None else match_doc.get("outcome", "unknown")
    elif len(verified_owner_team_ids) == 1:
        owner_tid = next(iter(verified_owner_team_ids))
        match_doc["outcome"] = "win" if owner_tid == int(winner) else "loss"
    elif self_row is not None:
        match_doc["outcome"] = "win" if int(self_row["team_id"]) == int(winner) else "loss"
    still_pending = any(p.get("post_status") == "pending" for p in players)
    if match_doc.get("status") != "unsupported_mode" or not still_pending:
        match_doc["status"] = "partial" if still_pending else "completed"
    _finalize_retrying_players_if_terminal(match_doc)
    match_doc["ended_at"] = match_doc.get("ended_at") or int(time.time())
    self_clan = next((p.get("clan_tag") for p in players if p.get("is_self")), None)
    _apply_highlights(players, self_clan)

    arena_uid = int(results.get("arena_unique_id") or 0)
    after_snapshot = (
        match_doc.get("status"),
        match_doc.get("outcome"),
        "replay",
        arena_uid if arena_uid > 0 else old_cov.get("replay_arena_unique_id"),
        players,
    )
    meaningful_change = before_snapshot != after_snapshot

    replay_player_count = sum(1 for p in players if p.get("post_source") == "replay")
    fp = replay_fingerprint or canonical_public_fingerprint(results)
    cov: dict[str, Any] = {
        **_compute_coverage(players, unsupported_mode=False),
        "result_source": "replay",
        "battle_duration_sec": duration_sec,
        "match_context": {
            **{key: context[key] for key in (
                "min_tier", "max_tier", "match_top_tier", "lobby_median_raw_xp", "short_game"
            )},
            "rating_model_version": RATING_V2_MODEL_VERSION,
            "baseline_snapshot_id": baselines.get("snapshot_id"),
        },
        "replay_attached_at": (
            old_cov.get("replay_attached_at")
            if not meaningful_change and old_cov.get("replay_attached_at")
            else int(time.time())
        ),
        "replay_fingerprint": fp,
        "replay_player_count": replay_player_count,
    }
    if updated_any:
        match_doc["rating_model_version"] = RATING_V2_MODEL_VERSION
    if replay_source and (meaningful_change or not old_cov.get("replay_source")):
        cov["replay_source"] = replay_source
    elif old_cov.get("replay_source"):
        cov["replay_source"] = old_cov["replay_source"]
    if arena_uid > 0:
        cov["replay_arena_unique_id"] = arena_uid
    if (
        old_cov.get("local_replay_unavailable")
        and replay_source == "squad_shared"
        and not _has_self_earnings(match_doc)
    ):
        for key in _LOCAL_REPLAY_UNAVAILABLE_KEYS:
            if key in old_cov:
                cov[key] = old_cov[key]
    match_doc["coverage"] = cov
    match_doc["summary"] = _build_match_summary(match_doc, players, lang=lang, finished=True)
    return meaningful_change
