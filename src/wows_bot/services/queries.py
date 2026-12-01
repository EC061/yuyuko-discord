"""Shared query & view-model service used by both the Discord bot and Desktop API."""

from __future__ import annotations

import asyncio
import random
import time
from collections import OrderedDict
from datetime import UTC, datetime, timedelta
from typing import Any

from wows_bot.clients.wg_api import PRIORITY_DISCORD, WGApiClient
from wows_bot.clients.yuyuko_rank import YuyukoRankClient
from wows_bot.config import Language, Realm
from wows_bot.db.accounts_repo import AccountsRepository
from wows_bot.db.repository import Repository, ShipMeta
from wows_bot.services.pr import calculate_pr_single_ship, classify_pr
from wows_bot.services.rating import classify_rating, compute_career_impact_pr, pr_to_rating
from wows_bot.services.stats_builder import (
    build_player_overview,
    build_recent_stats_view,
    build_ship_stats,
    compact_ship_snapshot,
    enrich_battle_record_rating,
)

RECENT_LIVE_TTL_SECONDS = 60.0
RECENT_LIVE_MAX_ENTRIES = 256
REPLAY_RECORD_WINDOW_SECONDS = 180


class QueryNotFoundError(LookupError):
    """Raised when a requested player, ship, clan, or history record does not exist."""

    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(message or code)
        self.code = code


class HiddenProfileError(RuntimeError):
    """Raised when a target WoWS player has hidden their profile."""

    def __init__(self, nickname: str) -> None:
        super().__init__(f"Hidden profile: {nickname}")
        self.nickname = nickname


class AmbiguousShipError(LookupError):
    """Raised when a ship query matches multiple ships with no exact match."""

    def __init__(self, matches: list[ShipMeta]) -> None:
        super().__init__("Multiple ships matched")
        self.matches = matches


class QueryService:
    """Orchestrator over Repository + WG API + Yuyuko Rank returning view dicts (short live-data cache only)."""

    def __init__(
        self,
        repo: Repository,
        wg: WGApiClient,
        yuyuko_rank: YuyukoRankClient,
        accounts_repo: AccountsRepository | None = None,
    ) -> None:
        self.repo = repo
        self.wg = wg
        self.yuyuko_rank = yuyuko_rank
        self.accounts = accounts_repo if accounts_repo is not None else AccountsRepository(repo.dbm)
        # Short-lived cache of live WG data for the recent-stats view, so switching 1/3/7/30-day
        # ranges is instant while a just-finished battle still shows up within a minute.
        self._recent_live: OrderedDict[
            tuple[str, int], tuple[float, list[dict[str, Any]], dict[str, Any] | None]
        ] = OrderedDict()
        # Concurrent cold-cache requests for the same account share one WG fetch.
        self._recent_inflight: dict[tuple[str, int], asyncio.Task[Any]] = {}

    async def search_player(
        self,
        realm: Realm,
        nickname: str,
        *,
        exact_only: bool = False,
        priority: int = PRIORITY_DISCORD,
    ) -> tuple[int, str]:
        nick = nickname.strip()
        if not nick:
            raise QueryNotFoundError("player_not_found")
        if exact_only:
            exact_map = await self.wg.search_accounts_exact_batch(realm, [nick], priority=priority)
            chosen = exact_map.get(nick.lower())
        else:
            matches = await self.wg.search_account(realm, nick, limit=5, priority=priority)
            exact = next((m for m in matches if str(m.get("nickname", "")).lower() == nick.lower()), None)
            chosen = exact or (matches[0] if matches else None)
        if not chosen:
            raise QueryNotFoundError("player_not_found")
        return int(chosen["account_id"]), str(chosen["nickname"])

    def resolve_ship(self, query: str) -> ShipMeta:
        matches = self.repo.search_ships(query, limit=6)
        if not matches:
            raise QueryNotFoundError("ship_not_found")
        q_low = query.strip().lower()
        for m in matches:
            if m.name_en.lower() == q_low or m.name_zh.lower() == q_low:
                return m
        if len(matches) == 1:
            return matches[0]
        raise AmbiguousShipError(matches)

    async def get_player_overview(
        self,
        realm: Realm,
        account_id: int,
        *,
        fallback_nickname: str = "",
        lang: Language = "zh",
        priority: int = PRIORITY_DISCORD,
    ) -> dict[str, Any]:
        batch = await self.wg.get_accounts_info_batch(realm, [account_id], priority=priority)
        acc_info = batch.get(account_id)
        if not acc_info:
            raise QueryNotFoundError("player_not_found")
        nick = str(acc_info.get("nickname") or fallback_nickname)
        if acc_info.get("hidden_profile"):
            raise HiddenProfileError(nick)

        ships_stats, clan = await asyncio.gather(
            self.wg.get_account_ships_stats(realm, account_id, priority=priority),
            self.wg.get_account_clan(realm, account_id, priority=priority),
        )
        ships_meta = self.repo.get_ships_map()
        expected_map = self.repo.get_pr_expected_map()
        view = build_player_overview(
            realm=realm,
            account_info=acc_info,
            ships_stats=ships_stats,
            clan_info=clan,
            ships_meta=ships_meta,
            expected_map=expected_map,
            lang=lang,
            baseline_meta=self.repo.get_pr_baseline_meta(),
        )
        self._attach_replay_impact(view, realm, account_id, view["pvp"]["ship_norm_pr"])
        return view

    async def get_ship_stats(
        self,
        realm: Realm,
        account_id: int,
        nickname: str,
        ship: ShipMeta,
        *,
        lang: Language = "zh",
        priority: int = PRIORITY_DISCORD,
    ) -> dict[str, Any]:
        entries = await self.wg.get_account_ships_stats(
            realm, account_id, ship_id=ship.ship_id, priority=priority
        )
        if not entries:
            raise QueryNotFoundError("ship_not_found")
        entry = entries[0]
        clan = await self.wg.get_account_clan(realm, account_id, priority=priority)
        expected_map = self.repo.get_pr_expected_map()
        view = {
            "realm": realm,
            "account_id": account_id,
            "nickname": nickname,
            "clan_tag": str(clan["tag"]) if clan else "",
            "ship_id": ship.ship_id,
            "ship_name": ship.display_name(lang),
            "ship_tier": ship.tier,
            "ship_type": ship.ship_type,
            "ship_icon": ship.icon_medium,
            **build_ship_stats(
                entry=entry,
                ship=ship,
                expected_map=expected_map,
                ships_meta=self.repo.get_ships_map(),
                baseline_meta=self.repo.get_pr_baseline_meta(),
                population_baselines=self.accounts.get_ship_population_baselines([ship.ship_id]),
            ),
        }
        self._attach_replay_impact(view, realm, account_id, view["pvp"]["ship_norm_pr"], ship_id=ship.ship_id)
        return view

    async def get_recent_stats(
        self,
        realm: Realm,
        account_id: int,
        nickname: str,
        *,
        days: int = 7,
        since_date: str | None = None,
        lang: Language = "zh",
        priority: int = PRIORITY_DISCORD,
    ) -> dict[str, Any] | None:
        today_utc = datetime.now(tz=UTC).date()
        if since_date:
            try:
                parsed = datetime.strptime(since_date.strip(), "%Y-%m-%d").date()
            except ValueError as exc:
                raise ValueError("invalid_since_date") from exc
            # Allow +1 UTC day so users east of UTC (e.g., UTC+8 between 00:00-08:00 local) can pick "today"
            if parsed > today_utc + timedelta(days=1):
                raise ValueError("since_date_in_future")
            effective_date = min(parsed, today_utc)
            age_days = (today_utc - effective_date).days
            if age_days > 365:
                raise ValueError("since_date_too_old")
            target_date = effective_date.strftime("%Y-%m-%d")
            clamped_days = max(1, age_days)
        else:
            clamped_days = max(1, min(365, days))
            target_date = (today_utc - timedelta(days=clamped_days)).strftime("%Y-%m-%d")
        baseline = self.repo.get_daily_snapshot_on_or_before(realm, account_id, target_date)
        if baseline is None:
            return None

        raw_ships, clan = await self._recent_live_data(realm, account_id, priority)
        cur_snaps = {int(e["ship_id"]): compact_ship_snapshot(e) for e in raw_ships if e.get("ship_id")}
        ships_meta = self.repo.get_ships_map()
        expected_map = self.repo.get_pr_expected_map()
        view = build_recent_stats_view(
            realm=realm,
            account_id=account_id,
            nickname=nickname,
            clan_tag=str(clan["tag"]) if clan else "",
            days=clamped_days,
            since_date=baseline["snapshot_date"],
            current_snapshots=cur_snaps,
            baseline_ships=baseline["ships"],
            ships_meta=ships_meta,
            expected_map=expected_map,
            lang=lang,
            baseline_meta=self.repo.get_pr_baseline_meta(),
        )
        if view is not None:
            since_ts = int(datetime.fromisoformat(view["since_date"]).replace(tzinfo=UTC).timestamp())
            self._attach_replay_impact(
                view, realm, account_id, view["summary"]["ship_norm_pr"], since_ts=since_ts
            )
        return view

    def _public_match_scores(
        self, realm: Realm, account_id: int, *, since_ts: int | None = None,
    ) -> list[dict[str, Any]]:
        tracked = self.repo.get_tracked_account(realm, account_id)
        if tracked and tracked.hidden_profile:
            purge = getattr(self.accounts, "delete_player_match_scores", None)
            if callable(purge):
                purge(realm, account_id)
            return []
        return self.accounts.get_player_match_scores(
            realm, account_id, since_ts=since_ts, limit=200,
        )

    def _attach_replay_impact(
        self,
        view: dict[str, Any],
        realm: Realm,
        account_id: int,
        ship_norm_pr: float,
        *,
        since_ts: int | None = None,
        ship_id: int | None = None,
    ) -> None:
        scores = self._public_match_scores(realm, account_id, since_ts=since_ts)
        replay, api = [], []
        for row in scores:
            if row["mode"] != "pvp" or row["actual_impact_pr"] is None or row["is_afk"]:
                continue
            if ship_id is not None and row["ship_id"] != ship_id:
                continue
            if row["signal_tier"] == "replay_verified":
                replay.append((row["actual_impact_pr"], 0.5 if row["short_game"] else 1.0))
            elif row["signal_tier"] == "api_exact":
                api.append(row["actual_impact_pr"])
        if replay or api:
            impact = compute_career_impact_pr(
                replay_impact_prs=replay, api_impact_prs=api, ship_norm_pr=ship_norm_pr
            )
            score = pr_to_rating(impact["impact_pr"])
            view["replay_impact"] = {
                **impact, "impact_rating": score, "impact_color": classify_rating(score)[1],
            }

    async def _recent_live_data(
        self, realm: Realm, account_id: int, priority: int
    ) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
        key = (realm, account_id)
        hit = self._recent_live.get(key)
        if hit is not None and hit[0] > time.monotonic():
            self._recent_live.move_to_end(key)
            return hit[1], hit[2]
        task = self._recent_inflight.get(key)
        if task is None:
            task = asyncio.ensure_future(self._fetch_recent_live(key, realm, account_id, priority))
            self._recent_inflight[key] = task
            task.add_done_callback(lambda _t: self._recent_inflight.pop(key, None))
        return await asyncio.shield(task)

    async def _fetch_recent_live(
        self, key: tuple[str, int], realm: Realm, account_id: int, priority: int
    ) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
        raw_ships, clan = await asyncio.gather(
            self.wg.get_account_ships_stats(realm, account_id, priority=priority),
            self.wg.get_account_clan(realm, account_id, priority=priority),
        )
        self._recent_live[key] = (time.monotonic() + RECENT_LIVE_TTL_SECONDS, raw_ships, clan)
        self._recent_live.move_to_end(key)
        while len(self._recent_live) > RECENT_LIVE_MAX_ENTRIES:
            self._recent_live.popitem(last=False)
        return raw_ships, clan

    def get_last_match_group(self, realm: Realm, account_id: int) -> dict[str, Any] | None:
        group = self.repo.get_latest_match_group_for_account(realm, account_id)
        if group is not None:
            self.enrich_battle_groups([group])
        return group

    def enrich_battle_groups(self, groups: list[dict[str, Any]]) -> None:
        records = [record for group in groups for record in group["records"]]
        if not records:
            return
        expected_map = self.repo.get_pr_expected_map()
        ships_meta = self.repo.get_ships_map()
        population = self.accounts.get_ship_population_baselines(list({r["ship_id"] for r in records}))
        earliest: dict[tuple[Realm, int], int] = {}
        for record in records:
            if record["battles_delta"] == 1:
                key = (record["realm"], record["account_id"])
                start = record["battle_time"] - REPLAY_RECORD_WINDOW_SECONDS
                earliest[key] = min(earliest.get(key, start), start)
        scores_by_account = {
            key: self._public_match_scores(*key, since_ts=start) for key, start in earliest.items()
        }
        for record in records:
            enrich_battle_record_rating(
                record, expected_map=expected_map, ships_meta=ships_meta, population_baselines=population,
            )
            if record["battles_delta"] != 1:
                continue
            mode = "pvp" if record["battle_type"].startswith("pvp") else record["battle_type"]
            matches = [
                row for row in scores_by_account[(record["realm"], record["account_id"])]
                if row["ship_id"] == record["ship_id"] and row["mode"] == mode
                and row["signal_tier"] == "replay_verified"
                and row["actual_impact_pr"] is not None and row["actual_rating_v2"] is not None
                and abs(row["played_at"] - record["battle_time"]) <= REPLAY_RECORD_WINDOW_SECONDS
            ]
            if len(matches) != 1:
                continue
            score = matches[0]
            record.update(
                signal_tier="replay_verified",
                base_xp=score["actual_base_xp"],
                impact_pr=score["actual_impact_pr"],
                impact_pr_color=classify_pr(score["actual_impact_pr"]).color,
                impact_rating=score["actual_rating_v2"],
                impact_rating_color=classify_rating(score["actual_rating_v2"])[1],
            )

    async def get_ship_rank(
        self,
        realm: Realm,
        ship: ShipMeta,
        *,
        limit: int = 15,
    ) -> tuple[list[dict[str, Any]], bool]:
        entries = await self.yuyuko_rank.fetch_ship_rank(realm, ship.ship_id)
        is_global = entries is not None and len(entries) > 0
        if not is_global:
            entries = self.repo.get_local_ship_leaderboard(realm, ship.ship_id, limit=limit)
            expected = self.repo.get_pr_expected_map().get(ship.ship_id)
            for e in entries:
                b = e["battles"]
                e["pr"] = classify_pr(
                    calculate_pr_single_ship(
                        b,
                        e["avg_damage"] * b,
                        e["avg_frags"] * b,
                        e["win_rate"] / 100.0 * b,
                        expected,
                    )
                ).value
        source_label = "yuyuko" if is_global else "wows_numbers"
        return [{**entry, "pr_source_label": source_label} for entry in (entries or [])[:limit]], is_global

    async def get_clan_info(
        self,
        realm: Realm,
        tag: str,
        *,
        priority: int = PRIORITY_DISCORD,
    ) -> dict[str, Any]:
        clans = await self.wg.search_clan(realm, tag.strip(), limit=5, priority=priority)
        chosen = next(
            (c for c in clans if str(c.get("tag", "")).lower() == tag.strip().lower()),
            None,
        ) or (clans[0] if clans else None)
        if not chosen:
            raise QueryNotFoundError("clan_not_found")
        detail = await self.wg.get_clan_info(realm, int(chosen["clan_id"]), priority=priority)
        if not detail:
            raise QueryNotFoundError("clan_not_found")

        members_raw = list((detail.get("members") or {}).values())
        members_raw.sort(key=lambda m: int(m.get("joined_at") or 0))
        members = [
            {
                "account_name": m.get("account_name", ""),
                "role": m.get("role", ""),
                "joined_at_str": datetime.fromtimestamp(int(m.get("joined_at") or 0), tz=UTC).strftime(
                    "%Y-%m-%d"
                ),
            }
            for m in members_raw
        ]
        created_ts = int(detail.get("created_at") or 0)
        return {
            "realm": realm,
            "clan_id": detail.get("clan_id"),
            "tag": detail.get("tag", ""),
            "name": detail.get("name", ""),
            "description": detail.get("description", ""),
            "leader_name": detail.get("leader_name", ""),
            "members_count": detail.get("members_count", len(members)),
            "created_at_str": datetime.fromtimestamp(created_ts, tz=UTC).strftime("%Y-%m-%d")
            if created_ts
            else "-",
            "members": members,
        }

    def roll_random_ship(
        self,
        *,
        tier: int | None = None,
        ship_type: str | None = None,
    ) -> ShipMeta | None:
        ships = list(self.repo.get_ships_map().values())
        if tier is not None:
            ships = [s for s in ships if s.tier == tier]
        if ship_type is not None:
            ships = [s for s in ships if s.ship_type == ship_type]
        if not ships:
            return None
        return random.choice(ships)
