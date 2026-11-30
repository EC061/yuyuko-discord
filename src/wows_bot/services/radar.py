"""Live in-game match radar ingestion (two-stage) and server-side post-game diff resolution."""

from __future__ import annotations

import asyncio
import hashlib
import re
import time
import uuid
from pathlib import Path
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
from wows_bot.services.events import EventBus
from wows_bot.services.pr import calculate_pr_aggregate, calculate_pr_single_ship, classify_pr
from wows_bot.services.rating import (
    RATING_MODEL_VERSION,
    compute_weighted_wr,
    predict_player_rating,
    rate_actual_match,
    summarize_teams_and_briefing,
)
from wows_bot.services.replay_results import (
    ReplayConstantsStore,
    ReplayResultsError,
    merge_results,
    normalize_results,
    parse_build,
    roster_key,
)
from wows_bot.services.stats_builder import extract_mode_bucket

_BOT_NAME_RE = re.compile(r"^:[^:]+:$")

# Post-game polling cadence (seconds) spanning a ~30-minute match horizon.
# First automatic poll waits 180s (3 min) so WG /ships/stats/ lag from players' previous matches
# isn't misattributed mid-battle; battle-end watcher & manual button trigger immediately via /finalize.
POSTGAME_POLL_DELAYS: tuple[int, ...] = (180, 60, 60, 75, 75, 75, 75, 75, 75, 75, 75, 75, 75, 75, 90, 90, 90, 90, 90, 90, 90)
POSTGAME_HORIZON_SECONDS = 1860  # 31 minutes max from match start


def normalize_match_bucket(match_group: str) -> tuple[str | None, str | None]:
    """Map WoWS `tempArenaInfo.json` matchGroup -> (stats_bucket, wg_extra_param).

    Returns (None, None) for unsupported modes (Clan Battles, Brawls, Events, Ops).
    """
    mg = (match_group or "").strip().lower()
    if mg in ("pvp", "random", "pvp_solo", "pvp_div2", "pvp_div3"):
        return "pvp", None
    if mg in ("ranked", "rank", "rank_solo", "ranked_solo"):
        return "rank_solo", "rank_solo"
    if mg in ("cooperative", "coop", "pve"):
        return "pve", "pve"
    return None, None


def _is_bot_name(name: str) -> bool:
    return bool(_BOT_NAME_RE.match(name.strip()))


def serialize_player_for_client(p: dict[str, Any]) -> dict[str, Any]:
    """Strip internal pre-match snapshot state before sending player rows to clients."""
    return {k: v for k, v in p.items() if k != "pre_ship_snapshot"}


def serialize_match_for_client(match_doc: dict[str, Any]) -> dict[str, Any]:
    """Consistent public serializer used by REST endpoints and WebSocket events."""
    return {
        **match_doc,
        "players": [serialize_player_for_client(p) for p in match_doc.get("players") or []],
    }


def match_roster_key(match_doc: dict[str, Any]) -> str:
    return roster_key(
        str(match_doc.get("realm") or ""),
        [(str(p.get("nickname") or ""), int(p.get("ship_id") or 0)) for p in match_doc.get("players") or []],
    )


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
    hidden_cnt = sum(1 for p in humans if p.get("post_status") == "hidden" or p.get("hidden_profile"))
    pending_cnt = sum(1 for p in humans if p.get("post_status") == "pending")
    unresolved_cnt = sum(1 for p in humans if p.get("post_status") == "unresolved")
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
    ) -> None:
        self.repo = repo
        self.replay_constants = ReplayConstantsStore(constants_cache_dir or Path("/tmp/wows_constants"))
        self.accounts = accounts_repo
        self.wg = wg
        self.events = events
        self.default_guild_id = default_guild_id
        self._active_user_ingests: set[str] = set()
        self._bg_tasks: set[asyncio.Task[None]] = set()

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
        if not force_refresh and existing is not None:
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
                skip_postgame=skip_postgame,
            )
            return serialize_match_for_client(doc)
        finally:
            if not handed_off:
                self._active_user_ingests.discard(owner_account_id)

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
        skip_postgame: bool,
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
                    await asyncio.to_thread(self.accounts.upsert_cached_names, realm, new_cache)
            except Exception as exc:
                logger.warning("Radar batch name resolution failed on {}: {}", realm, exc)

        # Stage 1B: 1 batch /account/info/ + 1 batch /clans/accountinfo/
        aids = list({aid for aid, _ in resolved_names.values()})
        acc_info_map: dict[int, dict[str, Any]] = {}
        clan_map: dict[int, dict[str, Any] | None] = {}
        if aids and self.wg.application_id:
            try:
                acc_info_map, clan_map = await asyncio.gather(
                    self.wg.get_accounts_info_batch(realm, aids, priority=PRIORITY_RADAR),
                    self.wg.get_accounts_clan_batch(realm, aids, priority=PRIORITY_RADAR),
                )
            except Exception as exc:
                logger.warning("Radar stage-1 batch info/clan failed on {}: {}", realm, exc)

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
            hidden = bool(info.get("hidden_profile")) if info else (not is_bot and aid is None)

            pvp_overall = ((info or {}).get("statistics") or {}).get("pvp") or {}
            acct_battles = int(pvp_overall.get("battles") or 0)
            acct_wins = int(pvp_overall.get("wins") or 0)
            acct_wr = round((acct_wins / acct_battles) * 100.0, 2) if acct_battles > 0 else None

            last_bt = int((info or {}).get("last_battle_time") or 0)
            last_bt_days = max(0, int((now - last_bt) // 86400)) if (last_bt > 0 and not hidden) else None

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
                    "ship_battles": None,
                    "ship_wr": None,
                    "ship_avg_damage": None,
                    "ship_pr": None,
                    "predicted_rating": None,
                    "predicted_tier": "hidden" if hidden else "pending",
                    "predicted_color": "#64748b",
                    "predicted_confidence": "hidden" if hidden else "pending",
                    "predicted_breakdown": {},
                    "pre_ship_snapshot": None,
                    "pre_account_battles": acct_battles,
                    "post_status": "bot"
                    if is_bot
                    else ("unsupported_mode" if unsupported_mode else ("hidden" if hidden else "pending")),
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
            "rating_model_version": RATING_MODEL_VERSION,
            "coverage": _compute_coverage(players, unsupported_mode=unsupported_mode),
            "summary": summarize_teams_and_briefing(players, lang=lang),
            "players": players,
            "created_at": now,
            "updated_at": now,
        }
        self.accounts.save_live_match(match_doc)
        self.events.publish_to_account(
            owner_account_id, {"type": "radar.stage1", "match": serialize_match_for_client(match_doc)}
        )

        # Launch Stage 2 per-player ship stats & Predicted Rating enrichment asynchronously
        task = asyncio.create_task(
            self._run_stage2(match_id, owner_account_id, lang=lang, skip_postgame=skip_postgame),
            name=f"radar-stage2-{match_id[:8]}",
        )
        self._bg_tasks.add(task)
        task.add_done_callback(self._bg_tasks.discard)
        return match_doc, True

    async def _run_stage2(
        self, match_id: str, owner_account_id: str, *, lang: str = "zh", skip_postgame: bool = False
    ) -> None:
        try:
            match_doc = self.accounts.get_live_match_internal(match_id)
            if match_doc is None:
                return

            realm: Realm = match_doc["realm"]  # type: ignore[assignment]
            stats_bucket, mode_extra = normalize_match_bucket(match_doc["match_group"])
            unsupported_mode = stats_bucket is None or skip_postgame

            expected_map = self.repo.get_pr_expected_map()
            ships_meta = self.repo.get_ships_map()
            pop_baselines = self.accounts.get_ship_population_baselines()

            players = match_doc["players"]
            pop_samples: list[dict[str, float | int]] = []

            async def _enrich_player(p: dict[str, Any]) -> None:
                if p.get("is_bot") or p.get("hidden_profile") or not p.get("account_id"):
                    return
                aid = int(p["account_id"])
                sid = int(p["ship_id"])
                if not self.wg.application_id:
                    return

                # Fetch trimmed PvP ship stats (cached 15m) for Account PR + Class/Tier + Active Ship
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
                    logger.debug("Radar stage2 ships/stats failed for {}:{}: {}", realm, aid, exc)
                    return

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
                        pop_samples.append(
                            {
                                "ship_id": esid,
                                "battles": b["battles"],
                                "avg_spotting": b["damage_scouting"] / b["battles"],
                                "avg_potential": (b["art_agro"] + b["torpedo_agro"]) / b["battles"],
                                "avg_planes": b["planes_killed"] / b["battles"],
                                "avg_survival": b["survived_battles"] / b["battles"],
                            }
                        )

                acct_pr = calculate_pr_aggregate(pr_rows, expected_map) if pr_rows else 0.0
                acct_pr_info = classify_pr(acct_pr)
                p["account_pr"] = acct_pr_info.value

                class_tier_stats = None
                if ct_battles >= 10:
                    class_tier_stats = {
                        "battles": ct_battles,
                        "win_rate": round((ct_wins / ct_battles) * 100.0, 2),
                        "pr": calculate_pr_aggregate(ct_pr_rows, expected_map),
                    }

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
                        ship_stats_view = {
                            "battles": sb["battles"],
                            "win_rate": swr,
                            "avg_damage": savg,
                            "avg_frags": sb["frags"] / sb["battles"],
                            "avg_spotting": sb["damage_scouting"] / sb["battles"],
                            "avg_potential": (sb["art_agro"] + sb["torpedo_agro"]) / sb["battles"],
                            "avg_planes": sb["planes_killed"] / sb["battles"],
                        }
                    else:
                        p["ship_battles"] = 0
                        p["ship_wr"] = 0.0
                        p["ship_avg_damage"] = 0
                        p["ship_pr"] = 0

                    # Capture mode-specific pre-match snapshot for post-game diff (never touches legacy ship_snapshots!)
                    if stats_bucket is not None:
                        p["pre_ship_snapshot"] = extract_mode_bucket(active_ship_entry, stats_bucket)
                else:
                    p["ship_battles"] = 0
                    p["ship_wr"] = 0.0
                    p["ship_avg_damage"] = 0
                    p["ship_pr"] = 0
                    if stats_bucket is not None:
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

                acct_wr_val = float(p["account_wr"]) if p.get("account_wr") is not None else 50.0
                ship_wr_val = float(p["ship_wr"]) if p.get("ship_wr") is not None else acct_wr_val
                p["weighted_wr"] = compute_weighted_wr(
                    account_battles=int(p.get("account_battles") or 0),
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
                    account_battles=int(p.get("account_battles") or 0),
                    account_wr=acct_wr_val,
                    account_pr=float(acct_pr),
                    ship_stats=ship_stats_view,
                    class_tier_stats=class_tier_stats,
                    expected_map=expected_map,
                    ships_meta=ships_meta,
                    population_baselines=pop_baselines,
                )
                p["predicted_rating"] = pred["predicted_rating"]
                p["predicted_tier"] = pred["tier_key"]
                p["predicted_color"] = pred["color"]
                p["predicted_confidence"] = pred["confidence"]
                p["predicted_breakdown"] = pred["breakdown"]

                self.events.publish_to_account(
                    owner_account_id,
                    {
                        "type": "radar.player_resolved",
                        "match_id": match_id,
                        "player": serialize_player_for_client(p),
                    },
                )

            # Bounded concurrency (4 tasks queued cleanly through WG priority limiter)
            sem = asyncio.Semaphore(4)

            async def _bounded(player: dict[str, Any]) -> None:
                async with sem:
                    await _enrich_player(player)

            await asyncio.gather(*[_bounded(p) for p in players], return_exceptions=True)

            if pop_samples:
                await asyncio.to_thread(self.accounts.record_ship_population_samples, pop_samples)

            self_clan = next((p.get("clan_tag") for p in players if p.get("is_self")), None)
            _apply_highlights(players, self_clan)
            match_doc["summary"] = summarize_teams_and_briefing(players, lang=lang)
            match_doc["coverage"] = _compute_coverage(players, unsupported_mode=unsupported_mode)
            match_doc["status"] = "unsupported_mode" if unsupported_mode else "post_pending"
            await asyncio.to_thread(self.accounts.save_live_match, match_doc)

            self.events.publish_to_account(
                owner_account_id,
                {"type": "radar.completed", "match": serialize_match_for_client(match_doc)},
            )

            # Schedule server-side Honker post-game resolution job (30-min horizon!)
            if not unsupported_mode and self.repo.dbm.postgame_queue is not None:
                self.repo.dbm.postgame_queue.enqueue(
                    {"type": "poll_postgame", "match_id": match_id, "attempt": 0, "lang": lang, "single_shot": False},
                    delay=float(POSTGAME_POLL_DELAYS[0]),
                )
        finally:
            self._active_user_ingests.discard(owner_account_id)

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
    ) -> dict[str, Any]:
        """Validate + store an uploaded replay results packet, then apply it to every owner's copy."""
        match_doc = self.accounts.get_live_match_for_owner(match_id, owner_account_id)
        if match_doc is None:
            raise LookupError("match_not_found")
        build = parse_build(client_version)
        if build is None:
            raise ReplayResultsError("bad_client_version")
        constants, constants_build = await self.replay_constants.get(build)
        normalized = await asyncio.to_thread(normalize_results, results, constants)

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

        merged = merge_results(self.accounts.get_replay_results(key), normalized)
        await asyncio.to_thread(
            self.accounts.save_replay_results,
            key,
            realm=realm,
            arena_unique_id=int(normalized["arena_unique_id"]),
            game_build=build,
            constants_build=constants_build,
            results=merged,
        )
        logger.info(
            "Replay results stored for match {} (build {}, constants {}, {} players)",
            match_id[:8],
            build,
            constants_build,
            len(normalized["players"]),
        )

        since = int(match_doc["started_at"]) - 6 * 3600
        siblings = await asyncio.to_thread(self.accounts.list_recent_live_matches, realm, since=since)
        updated_self = match_doc
        seen: set[str] = set()
        for doc in [match_doc, *siblings]:
            if doc["id"] in seen or match_roster_key(doc) != key:
                continue
            seen.add(doc["id"])
            if doc["id"] == match_doc["id"]:
                doc = match_doc
            self._apply_and_publish(doc, merged, lang=lang)
            if doc["id"] == match_doc["id"]:
                updated_self = doc
        return serialize_match_for_client(updated_self)

    def _apply_and_publish(self, match_doc: dict[str, Any], results: dict[str, Any], *, lang: str) -> None:
        apply_replay_results(
            match_doc,
            results,
            expected_map=self.repo.get_pr_expected_map(),
            ships_meta=self.repo.get_ships_map(),
            pop_baselines=self.accounts.get_ship_population_baselines(),
            lang=lang,
        )
        self.accounts.save_live_match(match_doc)
        self.events.publish_to_account(
            match_doc["owner_account_id"],
            {"type": "postgame.updated", "match": serialize_match_for_client(match_doc)},
        )

    def trigger_postgame_check(self, match_id: str, owner_account_id: str, *, lang: str = "zh") -> bool:
        """Enqueue an immediate post-game check (never multiplies existing recurring retry chains).

        Also supports manual rescue of recent (<24h) `partial` matches that still have `unresolved`
        players with saved pre-match snapshots, scheduling a bounded recurring rescue chain so the
        match always closes back out cleanly at its deadline.
        """
        match_doc = self.accounts.get_live_match_for_owner(match_id, owner_account_id)
        if match_doc is None or self.repo.dbm.postgame_queue is None:
            return False
        status = match_doc.get("status")
        now = int(time.time())
        if status == "partial":
            created_at = int(match_doc.get("created_at") or now)
            if now - created_at > 86400:
                return False
            reset_any = False
            for p in match_doc.get("players") or []:
                if p.get("post_status") == "unresolved" and p.get("pre_ship_snapshot") is not None:
                    p["post_status"] = "pending"
                    reset_any = True
            if not reset_any:
                return False
            match_doc["status"] = "post_pending"
            # Preserve original ended_at; extend only the retry deadline for this bounded rescue window.
            match_doc["deadline_at"] = now + 300
            match_doc["coverage"] = _compute_coverage(match_doc["players"], unsupported_mode=False)
            # Save reopened match and enqueue its recurring rescue job atomically in one transaction.
            with self.accounts.db.transaction() as tx:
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
            self.events.publish_to_account(
                match_doc["owner_account_id"],
                {"type": "postgame.updated", "match": serialize_match_for_client(match_doc)},
            )
            return True
        elif status != "post_pending":
            # Reject "live" (Stage 2 still hydrating snapshots), "completed", and "unsupported_mode".
            return False

        self.repo.dbm.postgame_queue.enqueue(
            {
                "type": "poll_postgame",
                "match_id": match_id,
                "attempt": 0,
                "lang": lang,
                "single_shot": True,
            },
            delay=1.5,
        )
        return True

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
            stored = self.accounts.get_replay_results(match_roster_key(match_doc))
            if stored is not None:
                self._apply_and_publish(match_doc, stored, lang=lang)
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
        changed_any = False

        # Any human still pending without a pre-match snapshot cannot be diffed; resolve honestly.
        for p in players:
            if (
                p.get("post_status") == "pending"
                and not p.get("is_bot")
                and not p.get("hidden_profile")
                and (not p.get("account_id") or p.get("pre_ship_snapshot") is None)
            ):
                p["post_status"] = "unresolved"
                changed_any = True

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
                    changed_any = True
                    continue

                cur_lbt = int(info.get("last_battle_time") or 0)
                pre_lbt = int(p.get("last_battle_time") or 0)
                if cur_lbt <= pre_lbt or cur_lbt < (started_at - 60):
                    continue
                if cur_lbt > max_valid_lbt:
                    p["post_status"] = "unresolved"
                    changed_any = True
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

                rated = rate_actual_match(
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
                )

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
                p["actual_pr"] = rated["actual_pr"]
                p["actual_rating"] = rated["actual_rating"]
                p["actual_tier"] = rated["tier_key"]
                p["actual_color"] = rated["color"]
                p["rating_delta"] = rated["delta"]
                p["performance_tag"] = rated["performance_tag"]
                changed_any = True

        remaining = [p for p in players if p.get("post_status") == "pending"]
        expired = now >= deadline_at

        # Infer outcome using account-deduplicated quorum + majority vote with positive winner evidence,
        # so a single lagged player or a draw (all actual_win=False) never produces a false win/loss.
        f_roster_aids: set[int] = set()
        e_roster_aids: set[int] = set()
        for p in players:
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
        for p in players:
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
            match_doc["outcome"] = "unknown"
        elif f_wins and e_wins and not any(f_wins) and not any(e_wins):
            match_doc["outcome"] = "draw"
        else:
            win_votes = sum(1 for w in f_wins if w) + sum(1 for w in e_wins if not w)
            loss_votes = sum(1 for w in f_wins if not w) + sum(1 for w in e_wins if w)
            # Require positive winner evidence (any(f_wins) for win, any(e_wins) for loss)
            # so a draw where only one side reported actual_win=False cannot flip to win/loss.
            if win_votes > loss_votes and any(f_wins) and (win_votes >= 2 * loss_votes or self_exact_win is True):
                match_doc["outcome"] = "win"
            elif loss_votes > win_votes and any(e_wins) and (loss_votes >= 2 * win_votes or self_exact_win is False):
                match_doc["outcome"] = "loss"
            else:
                match_doc["outcome"] = "unknown"

        if not remaining:
            has_unresolved = any(p.get("post_status") == "unresolved" for p in players)
            match_doc["status"] = "partial" if has_unresolved else "completed"
            match_doc["ended_at"] = match_doc.get("ended_at") or now
        elif expired:
            for p in remaining:
                p["post_status"] = "unresolved"
            match_doc["status"] = "partial"
            match_doc["ended_at"] = match_doc.get("ended_at") or now
            changed_any = True

        if changed_any or match_doc["status"] in ("completed", "partial"):
            self_clan = next((p.get("clan_tag") for p in players if p.get("is_self")), None)
            _apply_highlights(players, self_clan)
            match_doc["coverage"] = _compute_coverage(players, unsupported_mode=False)
            match_doc["summary"] = summarize_teams_and_briefing(players, lang=lang)
            await asyncio.to_thread(self.accounts.save_live_match, match_doc)
            self.events.publish_to_account(
                match_doc["owner_account_id"],
                {"type": "postgame.updated", "match": serialize_match_for_client(match_doc)},
            )

        if match_doc["status"] in ("completed", "partial") or single_shot:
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


def apply_replay_results(
    match_doc: dict[str, Any],
    results: dict[str, Any],
    *,
    expected_map: dict[int, Any],
    ships_meta: dict[int, ShipMeta],
    pop_baselines: dict[int, dict[str, float]] | None,
    lang: str = "zh",
) -> None:
    """Overwrite every matched player's post-game numbers with exact replay values (in place)."""
    rows = {(str(r["name"]).lower(), int(r["ship_id"])): r for r in results.get("players") or []}
    private = results.get("private") or {}
    winner = results.get("winner_team_id")
    players = match_doc.get("players") or []

    self_row = next(
        (rows.get((str(p.get("nickname") or "").lower(), int(p.get("ship_id") or 0))) for p in players if p.get("is_self")),
        None,
    )
    for p in players:
        row = rows.get((str(p.get("nickname") or "").lower(), int(p.get("ship_id") or 0)))
        if row is None:
            continue
        won = winner is not None and winner >= 0 and int(row["team_id"]) == int(winner)
        hidden = bool(p.get("hidden_profile"))
        predicted = None if hidden else p.get("predicted_rating")
        rated = rate_actual_match(
            ship_id=int(p.get("ship_id") or 0),
            tier=int(p.get("ship_tier") or 0),
            ship_type=str(p.get("ship_type") or ""),
            battles_delta=1,
            wins_delta=1 if won else 0,
            damage_delta=int(row["damage"]),
            frags_delta=int(row["frags"]),
            spotting_delta=int(row["spotting"]),
            potential_delta=int(row["potential"]),
            planes_delta=int(row["planes"]),
            attribution_status="exact",
            predicted_rating=predicted,
            expected_map=expected_map,
            ships_meta=ships_meta,
            population_baselines=pop_baselines,
        )
        earn = private.get(str(row["account_db_id"])) or {}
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
                "actual_pr": rated["actual_pr"],
                "actual_rating": rated["actual_rating"],
                "actual_tier": rated["tier_key"],
                "actual_color": rated["color"],
                "rating_delta": rated["delta"] if not hidden else None,
                "performance_tag": rated["performance_tag"] if not hidden else None,
                "actual_damage_received": int(row.get("damage_received") or 0),
                "actual_life_time_sec": int(row.get("life_time_sec") or 0),
                "actual_max_health": row.get("max_health"),
                "actual_damage_breakdown": dict(row.get("damage_breakdown") or {}),
                "actual_shots_main": int(row.get("shots_main") or 0),
                "actual_hits_main": int(row.get("hits_main") or 0),
                "actual_shots_torpedo": int(row.get("shots_torpedo") or 0),
                "actual_hits_torpedo": int(row.get("hits_torpedo") or 0),
                "actual_capture_points": int(row.get("capture_points") or 0),
                "actual_ribbons": dict(row.get("ribbons") or {}),
                "earned_xp": earn.get("xp"),
                "earned_credits": earn.get("credits"),
            }
        )

    if winner is None or winner < 0:
        match_doc["outcome"] = "draw" if winner is not None else match_doc.get("outcome", "unknown")
    elif self_row is not None:
        match_doc["outcome"] = "win" if int(self_row["team_id"]) == int(winner) else "loss"
    still_pending = any(p.get("post_status") == "pending" for p in players)
    if match_doc.get("status") != "unsupported_mode" or not still_pending:
        match_doc["status"] = "partial" if still_pending else "completed"
    match_doc["ended_at"] = match_doc.get("ended_at") or int(time.time())
    self_clan = next((p.get("clan_tag") for p in players if p.get("is_self")), None)
    _apply_highlights(players, self_clan)
    match_doc["coverage"] = {
        **_compute_coverage(players, unsupported_mode=False),
        "result_source": "replay",
        "battle_duration_sec": int(results.get("duration_sec") or 0),
    }
    match_doc["summary"] = summarize_teams_and_briefing(players, lang=lang)
