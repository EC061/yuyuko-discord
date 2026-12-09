"""Shared query & view-model service used by both the Discord bot and Desktop API."""

from __future__ import annotations

import asyncio
import random
import time
from collections import OrderedDict
from datetime import UTC, datetime, timedelta
from typing import Any

from loguru import logger

from wows_bot.clients.wg_api import PRIORITY_DISCORD, PRIORITY_POLLER, WGApiClient, WGApiError
from wows_bot.clients.yuyuko_rank import YuyukoRankClient
from wows_bot.config import Language, Realm
from wows_bot.db.accounts_repo import AccountsRepository
from wows_bot.db.repository import DAILY_SNAPSHOT_RETENTION_DAYS, Repository, ShipMeta
from wows_bot.services.pr import calculate_pr_single_ship, classify_pr
from wows_bot.services.rating import (
    classify_rating,
    compute_career_impact_pr,
    compute_career_impact_rating,
    impact_pr_to_rating_v2,
)
from wows_bot.services.stats_builder import (
    MATCH_SCORE_FUTURE_WINDOW_SECONDS,
    MATCH_SCORE_PAST_WINDOW_SECONDS,
    MATCH_SCORE_TIGHT_WINDOW_SECONDS,
    TRACKED_MODES,
    build_player_overview,
    build_recent_stats_view,
    build_ship_stats,
    compact_ship_snapshot,
    deduplicate_match_scores,
    enrich_battle_records_with_scores,
)

ACCOUNT_STATS_CACHE_TTL_SECONDS = 300
ACCOUNT_STATS_CACHE_MAX_AGE_SECONDS = 6 * 3600
RECENT_LIVE_TTL_SECONDS = 300.0
# Recent-stats lookback limit: baselines come from daily snapshots, which are kept this long.
RECENT_MAX_DAYS = DAILY_SNAPSHOT_RETENTION_DAYS
RECENT_LIVE_MAX_ENTRIES = 256
REPLAY_RECORD_WINDOW_SECONDS = MATCH_SCORE_PAST_WINDOW_SECONDS
REPLAY_RECORD_TIGHT_WINDOW_SECONDS = MATCH_SCORE_TIGHT_WINDOW_SECONDS
REPLAY_RECORD_FORWARD_TOLERANCE_SECONDS = MATCH_SCORE_FUTURE_WINDOW_SECONDS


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
        # Short-lived in-memory cache of live WG data for the recent-stats view.
        self._recent_live: OrderedDict[
            tuple[str, int], tuple[float, list[dict[str, Any]], dict[str, Any] | None]
        ] = OrderedDict()
        # Concurrent cold-cache requests for the same account share one WG fetch.
        self._recent_inflight: dict[tuple[str, int], asyncio.Task[Any]] = {}
        self._bundle_inflight: dict[tuple[str, int], tuple[asyncio.Task[Any], int]] = {}
        self._bg_bundle_refreshes: set[tuple[str, int]] = set()
        self._bg_tasks: set[asyncio.Task[Any]] = set()

    async def cancel_background_tasks(self) -> None:
        tasks: list[asyncio.Task[Any]] = []
        for task in list(self._bg_tasks):
            if not task.done():
                task.cancel()
                tasks.append(task)
        for task, _ in list(self._bundle_inflight.values()):
            if not task.done():
                task.cancel()
                tasks.append(task)
        for task in list(self._recent_inflight.values()):
            if not task.done():
                task.cancel()
                tasks.append(task)
        self._bg_tasks.clear()
        self._bg_bundle_refreshes.clear()
        self._bundle_inflight.clear()
        self._recent_inflight.clear()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    def _get_cached_bundle(self, realm: Realm, account_id: int) -> dict[str, Any] | None:
        getter = getattr(self.repo, "get_account_stats_cache", None)
        if not callable(getter):
            return None
        cached = getter(realm, account_id)
        return cached if isinstance(cached, dict) and "fetched_at" in cached else None

    async def _get_cached_bundle_async(self, realm: Realm, account_id: int) -> dict[str, Any] | None:
        getter = getattr(self.repo, "get_account_stats_cache", None)
        if not callable(getter):
            return None
        cached = await asyncio.to_thread(getter, realm, account_id)
        return cached if isinstance(cached, dict) and "fetched_at" in cached else None

    async def _purge_hidden_caches(self, realm: Realm, account_id: int) -> None:
        self._recent_live.pop((realm, int(account_id)), None)
        deleter = getattr(self.repo, "delete_account_stats_cache", None)
        if callable(deleter):
            await asyncio.to_thread(deleter, realm, account_id)

    async def _check_known_hidden(
        self,
        realm: Realm,
        account_id: int,
        cached: dict[str, Any] | None,
        *,
        fallback_nickname: str = "",
        force_refresh: bool = False,
    ) -> None:
        if cached is not None and isinstance(cached.get("account_info"), dict) and cached["account_info"].get("hidden_profile"):
            nick = str(cached["account_info"].get("nickname") or fallback_nickname)
            await self._purge_hidden_caches(realm, account_id)
            if not force_refresh:
                raise HiddenProfileError(nick)
        if not force_refresh:
            tracked = self.repo.get_tracked_account(realm, account_id)
            if tracked is not None and tracked.hidden_profile:
                await self._purge_hidden_caches(realm, account_id)
                raise HiddenProfileError(tracked.nickname or fallback_nickname)

    def _schedule_bundle_refresh(self, realm: Realm, account_id: int) -> None:
        key = (realm, int(account_id))
        if key in self._bg_bundle_refreshes or key in self._bundle_inflight:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        self._bg_bundle_refreshes.add(key)

        async def _runner() -> None:
            try:
                await self._fetch_and_cache_bundle(realm, account_id, priority=PRIORITY_POLLER)
            except asyncio.CancelledError:
                raise
            except (QueryNotFoundError, HiddenProfileError, WGApiError) as exc:
                logger.debug("Background account stats refresh skipped {}:{}: {}", realm, account_id, exc)
            except Exception as exc:
                logger.debug("Background account stats refresh error {}:{}: {}", realm, account_id, exc)
            finally:
                self._bg_bundle_refreshes.discard(key)

        task = loop.create_task(_runner(), name=f"acct-stats-refresh-{realm}-{account_id}")
        self._bg_tasks.add(task)
        task.add_done_callback(self._bg_tasks.discard)

    @staticmethod
    def _consume_task_exception(task: asyncio.Task[Any]) -> None:
        if not task.cancelled():
            task.exception()

    async def _fetch_and_cache_bundle(
        self,
        realm: Realm,
        account_id: int,
        *,
        priority: int,
        force_refresh: bool = False,
    ) -> tuple[dict[str, Any], list[dict[str, Any]], dict[str, Any] | None, int]:
        key = (realm, int(account_id))
        existing = self._bundle_inflight.get(key)
        task: asyncio.Task[Any] | None = None
        if existing is not None:
            existing_task, existing_prio = existing
            # Never force a high-priority manual refresh to wait behind a low-priority background fetch.
            if not (force_refresh and existing_prio > priority):
                task = existing_task
        if task is None:
            task = asyncio.ensure_future(self._do_fetch_and_cache_bundle(realm, account_id, priority=priority))
            self._bundle_inflight[key] = (task, priority)

            def _cleanup(_t: asyncio.Task[Any]) -> None:
                cur = self._bundle_inflight.get(key)
                if cur is not None and cur[0] is _t:
                    self._bundle_inflight.pop(key, None)
                self._consume_task_exception(_t)

            task.add_done_callback(_cleanup)
        return await asyncio.shield(task)

    async def _do_fetch_and_cache_bundle(
        self,
        realm: Realm,
        account_id: int,
        *,
        priority: int,
    ) -> tuple[dict[str, Any], list[dict[str, Any]], dict[str, Any] | None, int]:
        fetch_started_at = int(time.time())
        batch = await self.wg.get_accounts_info_batch(realm, [account_id], priority=priority)
        acc_info = batch.get(account_id)
        if not acc_info:
            raise QueryNotFoundError("player_not_found")
        nick = str(acc_info.get("nickname") or "")
        if acc_info.get("hidden_profile"):
            await self._purge_hidden_caches(realm, account_id)
            tracked = self.repo.get_tracked_account(realm, account_id)
            if tracked is not None and not tracked.hidden_profile:
                self.repo.update_tracked_account_poll_state(
                    realm=realm, account_id=account_id, nickname=nick or tracked.nickname, hidden_profile=True
                )
            raise HiddenProfileError(nick)

        ships_stats, clan = await asyncio.gather(
            self.wg.get_account_ships_stats(realm, account_id, priority=priority),
            self.wg.get_account_clan(realm, account_id, priority=priority),
        )
        now_ts = fetch_started_at
        upsert = getattr(self.repo, "upsert_account_stats_cache", None)
        if callable(upsert):
            now_ts = await asyncio.to_thread(
                upsert,
                realm,
                account_id,
                account_info=acc_info,
                ships_stats=ships_stats,
                clan=clan,
                fetched_at=fetch_started_at,
            )
        # Clear tracked hidden flag if player just un-hid their profile
        tracked = self.repo.get_tracked_account(realm, account_id)
        if tracked is not None and tracked.hidden_profile:
            self.repo.update_tracked_account_poll_state(
                realm=realm, account_id=account_id, nickname=nick or tracked.nickname, hidden_profile=False
            )
        # Keep in-memory recent cache in sync too
        key = (realm, int(account_id))
        self._recent_live[key] = (time.monotonic() + RECENT_LIVE_TTL_SECONDS, ships_stats, clan)
        self._recent_live.move_to_end(key)
        while len(self._recent_live) > RECENT_LIVE_MAX_ENTRIES:
            self._recent_live.popitem(last=False)
        return acc_info, ships_stats, clan, now_ts

    async def _get_account_bundle(
        self,
        realm: Realm,
        account_id: int,
        *,
        priority: int,
        fallback_nickname: str = "",
        force_refresh: bool = False,
    ) -> tuple[dict[str, Any], list[dict[str, Any]], dict[str, Any] | None, int]:
        cached = await self._get_cached_bundle_async(realm, account_id)
        await self._check_known_hidden(
            realm, account_id, cached, fallback_nickname=fallback_nickname, force_refresh=force_refresh
        )
        if cached is not None and not force_refresh:
            fetched_at = int(cached["fetched_at"])
            age = int(time.time()) - fetched_at
            if age < ACCOUNT_STATS_CACHE_MAX_AGE_SECONDS:
                if age >= ACCOUNT_STATS_CACHE_TTL_SECONDS:
                    self._schedule_bundle_refresh(realm, account_id)
                return cached["account_info"], cached["ships_stats"], cached["clan"], fetched_at
        try:
            return await self._fetch_and_cache_bundle(
                realm, account_id, priority=priority, force_refresh=force_refresh
            )
        except WGApiError:
            if cached is not None and not (cached.get("account_info") or {}).get("hidden_profile"):
                return (
                    cached["account_info"],
                    cached["ships_stats"],
                    cached["clan"],
                    int(cached["fetched_at"]),
                )
            raise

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
        force_refresh: bool = False,
    ) -> dict[str, Any]:
        try:
            acc_info, ships_stats, clan, fetched_at = await self._get_account_bundle(
                realm,
                account_id,
                priority=priority,
                fallback_nickname=fallback_nickname,
                force_refresh=force_refresh,
            )
        except HiddenProfileError as exc:
            raise HiddenProfileError(exc.nickname or fallback_nickname) from exc
        if acc_info.get("hidden_profile"):
            await self._purge_hidden_caches(realm, account_id)
            raise HiddenProfileError(str(acc_info.get("nickname") or fallback_nickname))

        ships_meta = self.repo.get_ships_map()
        expected_map = self.repo.get_pr_expected_map()
        played_ship_ids = [
            int(e["ship_id"])
            for e in ships_stats
            if e.get("ship_id")
            and any(int((e.get(m) or {}).get("battles") or 0) > 0 for m in ("pvp", *TRACKED_MODES))
        ]
        pop_baselines = (
            self.accounts.get_ship_population_baselines(played_ship_ids)
            if played_ship_ids and hasattr(self.accounts, "get_ship_population_baselines")
            else None
        )
        scores = self._public_match_scores(realm, account_id) if played_ship_ids else []
        ship_last_bt = {
            int(e["ship_id"]): int(e["last_battle_time"])
            for e in ships_stats
            if e.get("ship_id") and int(e.get("last_battle_time") or 0) > 0
        }
        overlay_scores = self._filter_scores_for_snapshot(
            scores, fetched_at=fetched_at, ship_last_battle_times=ship_last_bt
        )
        view = build_player_overview(
            realm=realm,
            account_info=acc_info,
            ships_stats=ships_stats,
            clan_info=clan,
            ships_meta=ships_meta,
            expected_map=expected_map,
            lang=lang,
            baseline_meta=self.repo.get_pr_baseline_meta(),
            population_baselines=pop_baselines,
            match_scores=overlay_scores,
        )
        view["cached_at"] = fetched_at
        self._attach_replay_impact(
            view,
            realm,
            account_id,
            view["pvp"]["ship_norm_pr"],
            prior_rating=view["pvp"].get("api_impact_rating"),
            scores=scores,
        )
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
        force_refresh: bool = False,
    ) -> dict[str, Any]:
        entry: dict[str, Any] | None = None
        clan: dict[str, Any] | None = None
        fetched_at = int(time.time())

        cached = await self._get_cached_bundle_async(realm, account_id)
        await self._check_known_hidden(
            realm, account_id, cached, fallback_nickname=nickname, force_refresh=force_refresh
        )
        if cached is not None and not force_refresh:
            fetched_at = int(cached["fetched_at"])
            age = int(time.time()) - fetched_at
            if age < ACCOUNT_STATS_CACHE_MAX_AGE_SECONDS:
                is_stale = age >= ACCOUNT_STATS_CACHE_TTL_SECONDS
                entry = next(
                    (r for r in cached["ships_stats"] if int(r.get("ship_id") or 0) == ship.ship_id),
                    None,
                )
                clan = cached["clan"]
                if entry is not None:
                    if is_stale:
                        self._schedule_bundle_refresh(realm, account_id)
                elif not is_stale:
                    raise QueryNotFoundError("ship_not_found")
                # If entry is missing and cache is stale (>= 5m), fall through to live WG refresh

        if entry is None:
            refreshed_bundle = False
            try:
                _, fresh_ships, fresh_clan, fetched_at = await self._fetch_and_cache_bundle(
                    realm, account_id, priority=priority, force_refresh=force_refresh
                )
                refreshed_bundle = True
                clan = fresh_clan
                entry = next(
                    (r for r in fresh_ships if int(r.get("ship_id") or 0) == ship.ship_id),
                    None,
                )
                if entry is None:
                    raise QueryNotFoundError("ship_not_found")
            except QueryNotFoundError as exc:
                if refreshed_bundle:
                    raise
                # Fallback when account_info batch returns empty (e.g. narrow unit-test mocks)
                entries = await self.wg.get_account_ships_stats(
                    realm, account_id, ship_id=ship.ship_id, priority=priority
                )
                if not entries:
                    raise QueryNotFoundError("ship_not_found") from exc
                entry = entries[0]
                clan = await self.wg.get_account_clan(realm, account_id, priority=priority)
                fetched_at = int(time.time())
            except WGApiError:
                if cached is not None and not (cached.get("account_info") or {}).get("hidden_profile"):
                    entry = next(
                        (r for r in cached["ships_stats"] if int(r.get("ship_id") or 0) == ship.ship_id),
                        None,
                    )
                    clan = cached["clan"]
                    fetched_at = int(cached["fetched_at"])
                    if entry is None:
                        raise QueryNotFoundError("ship_not_found") from None
                else:
                    raise

        expected_map = self.repo.get_pr_expected_map()
        ship_scores = self._public_match_scores(realm, account_id, ship_id=ship.ship_id)
        ship_lbt = int(entry.get("last_battle_time") or 0)
        ship_overlay_scores = self._filter_scores_for_snapshot(
            ship_scores,
            fetched_at=fetched_at,
            ship_last_battle_times={ship.ship_id: ship_lbt} if ship_lbt > 0 else None,
        )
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
            "cached_at": fetched_at,
            **build_ship_stats(
                entry=entry,
                ship=ship,
                expected_map=expected_map,
                ships_meta=self.repo.get_ships_map(),
                baseline_meta=self.repo.get_pr_baseline_meta(),
                population_baselines=self.accounts.get_ship_population_baselines([ship.ship_id]),
                match_scores=ship_overlay_scores,
            ),
        }
        self._attach_replay_impact(
            view,
            realm,
            account_id,
            view["pvp"]["ship_norm_pr"],
            ship_id=ship.ship_id,
            prior_rating=view["pvp"].get("api_impact_rating"),
            scores=ship_scores,
        )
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
        force_refresh: bool = False,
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
            if age_days > RECENT_MAX_DAYS:
                raise ValueError("since_date_too_old")
            target_date = effective_date.strftime("%Y-%m-%d")
            clamped_days = max(1, age_days)
        else:
            clamped_days = max(1, min(RECENT_MAX_DAYS, days))
            target_date = (today_utc - timedelta(days=clamped_days)).strftime("%Y-%m-%d")
        # Retention floor: even before pruning catches up, never compare against a >60-day-old baseline.
        floor_date = (today_utc - timedelta(days=RECENT_MAX_DAYS)).strftime("%Y-%m-%d")
        baseline = self.repo.get_daily_snapshot_on_or_before(realm, account_id, target_date, min_date=floor_date)
        if baseline is None:
            return None

        cached = await self._get_cached_bundle_async(realm, account_id)
        await self._check_known_hidden(
            realm, account_id, cached, fallback_nickname=nickname, force_refresh=force_refresh
        )
        fetched_at = int(time.time())
        use_cached = (
            cached is not None
            and not force_refresh
            and (int(time.time()) - int(cached["fetched_at"])) < ACCOUNT_STATS_CACHE_MAX_AGE_SECONDS
        )
        if use_cached and cached is not None:
            raw_ships = cached["ships_stats"]
            clan = cached["clan"]
            fetched_at = int(cached["fetched_at"])
            if (int(time.time()) - fetched_at) >= ACCOUNT_STATS_CACHE_TTL_SECONDS:
                self._schedule_bundle_refresh(realm, account_id)
        else:
            try:
                _, raw_ships, clan, fetched_at = await self._fetch_and_cache_bundle(
                    realm, account_id, priority=priority, force_refresh=force_refresh
                )
            except HiddenProfileError as exc:
                await self._purge_hidden_caches(realm, account_id)
                raise HiddenProfileError(exc.nickname or nickname) from exc
            except QueryNotFoundError:
                raw_ships, clan = await self._recent_live_data(realm, account_id, priority)
                fetched_at = int(time.time())
            except WGApiError:
                if cached is not None and not (cached.get("account_info") or {}).get("hidden_profile"):
                    raw_ships = cached["ships_stats"]
                    clan = cached["clan"]
                    fetched_at = int(cached["fetched_at"])
                else:
                    raise

        cur_snaps = {int(e["ship_id"]): compact_ship_snapshot(e) for e in raw_ships if e.get("ship_id")}
        ships_meta = self.repo.get_ships_map()
        expected_map = self.repo.get_pr_expected_map()
        baseline_ships = baseline["ships"]
        recent_ship_ids = [
            sid
            for sid, cur_ship in cur_snaps.items()
            if int((cur_ship.get("pvp") or {}).get("battles") or 0)
            > int(((baseline_ships.get(sid) or {}).get("pvp") or {}).get("battles") or 0)
        ]
        midnight_ts = int(datetime.fromisoformat(baseline["snapshot_date"]).replace(tzinfo=UTC).timestamp())
        snap_last_bt = int((baseline.get("summary") or {}).get("last_battle_time") or 0)
        # Keep a 20-min grace buffer before the baseline snapshot's last_battle_time for matches
        # already queued/in-progress when the snapshot was captured.
        since_ts = max(midnight_ts, snap_last_bt - 1200) if snap_last_bt > 0 else midnight_ts
        recent_scores = (
            self._public_match_scores(realm, account_id, mode="pvp", since_ts=since_ts)
            if recent_ship_ids
            else []
        )
        recent_ship_lbt = {
            int(e["ship_id"]): int(e["last_battle_time"])
            for e in raw_ships
            if e.get("ship_id") and int(e.get("last_battle_time") or 0) > 0
        }
        recent_overlay_scores = self._filter_scores_for_snapshot(
            recent_scores, fetched_at=fetched_at, ship_last_battle_times=recent_ship_lbt
        )
        pop_baselines = (
            self.accounts.get_ship_population_baselines(recent_ship_ids)
            if recent_ship_ids and hasattr(self.accounts, "get_ship_population_baselines")
            else None
        )
        view = build_recent_stats_view(
            realm=realm,
            account_id=account_id,
            nickname=nickname,
            clan_tag=str(clan["tag"]) if clan else "",
            days=clamped_days,
            since_date=baseline["snapshot_date"],
            current_snapshots=cur_snaps,
            baseline_ships=baseline_ships,
            ships_meta=ships_meta,
            expected_map=expected_map,
            lang=lang,
            baseline_meta=self.repo.get_pr_baseline_meta(),
            population_baselines=pop_baselines,
            match_scores=recent_overlay_scores,
        )
        if view is not None:
            view["cached_at"] = fetched_at
            self._attach_replay_impact(
                view,
                realm,
                account_id,
                view["summary"]["ship_norm_pr"],
                since_ts=since_ts,
                prior_rating=view["summary"].get("api_impact_rating"),
                scores=recent_scores,
            )
        return view

    @staticmethod
    def _filter_scores_for_snapshot(
        scores: list[dict[str, Any]],
        *,
        fetched_at: int,
        ship_last_battle_times: dict[int, int] | None = None,
    ) -> list[dict[str, Any]]:
        """Keep only deduplicated battle scores that could have finished before `fetched_at`.

        Deduplicates replay/API pairs (and battle-level AFK) FIRST so an unfinished replay's finish time
        (`played_at + duration_sec`) also suppresses its paired `api_exact` row, rather than letting the
        paired API row survive after the unfinished replay is discarded.
        """
        deduped = deduplicate_match_scores(scores, exclude_afk=True)
        out: list[dict[str, Any]] = []
        for row in deduped:
            played_at = int(row.get("played_at") or 0)
            duration_sec = max(0, int(row.get("duration_sec") or 0))
            if played_at > fetched_at:
                continue
            if duration_sec > 0 and (played_at + duration_sec) > fetched_at:
                continue
            if ship_last_battle_times:
                sid = int(row.get("ship_id") or 0)
                ship_lbt = int(ship_last_battle_times.get(sid) or 0)
                if ship_lbt > 0 and played_at > ship_lbt:
                    continue
            out.append(row)
        return out

    def _public_match_scores(
        self,
        realm: Realm,
        account_id: int,
        *,
        mode: str | None = None,
        ship_id: int | None = None,
        since_ts: int | None = None,
        until_ts: int | None = None,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        tracked = self.repo.get_tracked_account(realm, account_id)
        if tracked and tracked.hidden_profile:
            purge = getattr(self.accounts, "delete_player_match_scores", None)
            if callable(purge):
                purge(realm, account_id)
            return []
        # Keep AFK replay rows in the SQL result so `deduplicate_match_scores` can resolve AFK status
        # at the battle level (letting an AFK replay suppress its paired `api_exact` row).
        return self.accounts.get_player_match_scores(
            realm,
            account_id,
            mode=mode,
            ship_id=ship_id,
            since_ts=since_ts,
            until_ts=until_ts,
            signal_tiers=("replay_verified", "api_exact"),
            exclude_afk=False,
            require_rating_v2=True,
            limit=limit,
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
        prior_rating: float | None = None,
        scores: list[dict[str, Any]] | None = None,
    ) -> None:
        if scores is None:
            scores = self._public_match_scores(
                realm, account_id, mode="pvp", ship_id=ship_id, since_ts=since_ts
            )
        deduped = deduplicate_match_scores(scores, mode="pvp", exclude_afk=True)
        replay_pr: list[tuple[float, float]] = []
        api_pr: list[float] = []
        replay_r: list[tuple[float, float]] = []
        api_r: list[float] = []
        for row in deduped:
            if ship_id is not None and row["ship_id"] != ship_id:
                continue
            if row["signal_tier"] == "replay_verified":
                w = 0.5 if row["short_game"] else 1.0
                replay_pr.append((float(row["actual_impact_pr"]), w))
                if row.get("actual_rating_v2") is not None:
                    replay_r.append((float(row["actual_rating_v2"]), w))
            elif row["signal_tier"] == "api_exact":
                api_pr.append(float(row["actual_impact_pr"]))
                if row.get("actual_rating_v2") is not None:
                    api_r.append(float(row["actual_rating_v2"]))
        if replay_pr or api_pr:
            impact = compute_career_impact_pr(
                replay_impact_prs=replay_pr, api_impact_prs=api_pr, ship_norm_pr=ship_norm_pr
            )
            if replay_r or api_r:
                prior = (
                    float(prior_rating)
                    if prior_rating is not None
                    else impact_pr_to_rating_v2(ship_norm_pr)
                )
                score = compute_career_impact_rating(
                    replay_ratings=replay_r, api_ratings=api_r, prior_rating=prior
                )
            else:
                score = impact_pr_to_rating_v2(impact["impact_pr"])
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

            def _cleanup(_t: asyncio.Task[Any]) -> None:
                if self._recent_inflight.get(key) is _t:
                    self._recent_inflight.pop(key, None)
                self._consume_task_exception(_t)

            task.add_done_callback(_cleanup)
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
        enrich_battle_records_with_scores(
            records,
            repo=self.repo,
            accounts_repo=self.accounts,
            expected_map=expected_map,
            ships_meta=ships_meta,
            population_baselines=population,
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
