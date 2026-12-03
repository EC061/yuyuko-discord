"""Batched WG poller, atomic diff engine, and scoped squadmate recheck logic."""

from __future__ import annotations

import asyncio
import time
from datetime import UTC, datetime

from loguru import logger

from wows_bot.clients.pr_source import PRSourceClient
from wows_bot.clients.wg_api import PRIORITY_POLLER, WGApiClient, WGApiError
from wows_bot.config import SUPPORTED_REALMS, Realm, Settings
from wows_bot.db.repository import Repository
from wows_bot.services.stats_builder import compact_ship_snapshot, compute_ship_deltas


class ShipsStatsLagError(RuntimeError):
    """Raised when WG /account/info last_battle_time advances before /ships/stats updates."""


class PollerService:
    def __init__(
        self,
        settings: Settings,
        repo: Repository,
        wg_client: WGApiClient,
        pr_client: PRSourceClient,
    ) -> None:
        self.settings = settings
        self.repo = repo
        self.wg = wg_client
        self.pr_client = pr_client
        self._in_flight_diffs: set[tuple[str, int]] = set()
        self._retrying_polls: dict[tuple[str, int], float] = {}

    async def sync_reference_data(self) -> None:
        """Refresh PR expected values and WG ship encyclopedia (offloaded to thread)."""
        fetch_with_meta = getattr(self.pr_client, "fetch_expected_values_with_meta", None)
        if fetch_with_meta is None:
            pr_values = await self.pr_client.fetch_expected_values()
            if pr_values:
                await asyncio.to_thread(self.repo.upsert_pr_expected_snapshot, pr_values)
        else:
            result = await fetch_with_meta()
            if result.values:
                snapshot = await asyncio.to_thread(
                    self.repo.upsert_pr_expected_snapshot,
                    result.values,
                    source=result.source,
                    fetched_at=result.fetched_at,
                    content_hash=result.content_hash,
                    is_fallback=result.is_fallback,
                )
                if not snapshot["activated"]:
                    logger.warning("Kept PR baseline snapshot {} ({})", snapshot["snapshot_id"], snapshot["reason"])

        try:
            ships = await self.wg.fetch_encyclopedia_ships(self.settings.default_realm)
            if ships:
                preserve_zh = not getattr(self.wg, "last_encyclopedia_had_vortex", True)
                await asyncio.to_thread(self.repo.upsert_ships, ships, preserve_existing_zh=preserve_zh)
                ship_tags = getattr(self.wg, "last_encyclopedia_ship_tags", None)
                if ship_tags:
                    await asyncio.to_thread(self.repo.upsert_encyclopedia_ship_tags, ship_tags)
        except Exception as exc:
            logger.warning("Failed to sync WG encyclopedia: {}", exc)

    async def poll_all_realms(self) -> int:
        if not self.settings.wg_application_id:
            return 0
        enqueued = 0
        for realm in SUPPORTED_REALMS:
            enqueued += await self.poll_realm(realm)
        return enqueued

    async def poll_realm(
        self,
        realm: Realm,
        *,
        only_account_ids: set[int] | None = None,
        exclude_account_ids: set[int] | None = None,
    ) -> int:
        accounts = self.repo.list_tracked_accounts(realm)
        if only_account_ids is not None:
            accounts = [a for a in accounts if a.account_id in only_account_ids]
        if exclude_account_ids:
            accounts = [a for a in accounts if a.account_id not in exclude_account_ids]
        if not accounts:
            return 0

        aids = [a.account_id for a in accounts]
        by_id = {a.account_id: a for a in accounts}
        try:
            batch = await self.wg.get_accounts_info_batch(
                realm,
                aids,
                fields="account_id,nickname,last_battle_time,hidden_profile",
                priority=PRIORITY_POLLER,
            )
        except Exception as exc:
            logger.warning("Batch account/info poll failed for {}: {}", realm, exc)
            return 0

        poll_q = self.repo.dbm.poll_queue
        enqueued = 0
        for aid, info in batch.items():
            tracked = by_id.get(aid)
            if tracked is None:
                continue
            hidden = bool(info.get("hidden_profile"))
            nickname = str(info.get("nickname") or tracked.nickname)
            last_bt = int(info.get("last_battle_time") or 0)

            if hidden:
                if not tracked.hidden_profile:
                    self.repo.update_tracked_account_poll_state(
                        realm=realm,
                        account_id=aid,
                        nickname=nickname,
                        hidden_profile=True,
                    )
                deleter = getattr(self.repo, "delete_account_stats_cache", None)
                if callable(deleter):
                    await asyncio.to_thread(deleter, realm, aid)
                continue

            needs_seed = not tracked.baseline_seeded
            has_new_battle = last_bt > tracked.last_battle_time

            if needs_seed or has_new_battle:
                key = (realm, aid)
                if key in self._in_flight_diffs or self.has_pending_retry(realm, aid):
                    continue
                if poll_q is not None:
                    poll_q.enqueue(
                        {
                            "type": "fetch_player_diff",
                            "realm": realm,
                            "account_id": aid,
                            "nickname": nickname,
                            "last_battle_time": last_bt,
                            "first_seen_at": int(time.time()),
                        }
                    )
                    self._in_flight_diffs.add(key)
                    enqueued += 1
            elif nickname != tracked.nickname or tracked.hidden_profile:
                self.repo.update_tracked_account_poll_state(
                    realm=realm,
                    account_id=aid,
                    nickname=nickname,
                    hidden_profile=False,
                )
        return enqueued

    def has_in_flight_diff(self, realm: Realm, account_id: int) -> bool:
        return (realm, account_id) in self._in_flight_diffs

    def mark_retry_pending(self, realm: Realm, account_id: int, ttl_s: float) -> None:
        now = time.monotonic()
        expired = [k for k, exp in self._retrying_polls.items() if exp <= now]
        for k in expired:
            self._retrying_polls.pop(k, None)
        self._retrying_polls[(realm, account_id)] = now + max(1.0, ttl_s)

    def clear_retry_pending(self, realm: Realm, account_id: int) -> None:
        self._retrying_polls.pop((realm, account_id), None)

    def has_pending_retry(self, realm: Realm, account_id: int) -> bool:
        key = (realm, account_id)
        exp = self._retrying_polls.get(key)
        if exp is None:
            return False
        if exp <= time.monotonic():
            self._retrying_polls.pop(key, None)
            return False
        return True

    async def process_player_diff(
        self,
        realm: Realm,
        account_id: int,
        *,
        nickname: str | None = None,
        last_battle_time: int | None = None,
        first_seen_at: int | None = None,
    ) -> list[int]:
        """Fetch per-ship stats, compute diffs, and commit snapshot + battles + outbox atomically."""
        key = (realm, account_id)
        self._in_flight_diffs.add(key)
        try:
            return await self._process_player_diff_inner(
                realm,
                account_id,
                nickname=nickname,
                last_battle_time=last_battle_time,
                first_seen_at=first_seen_at,
            )
        finally:
            self._in_flight_diffs.discard(key)

    async def _process_player_diff_inner(
        self,
        realm: Realm,
        account_id: int,
        *,
        nickname: str | None,
        last_battle_time: int | None,
        first_seen_at: int | None,
    ) -> list[int]:
        tracked = self.repo.get_tracked_account(realm, account_id)
        if tracked is None:
            return []

        if tracked.hidden_profile and last_battle_time is None:
            return []

        if last_battle_time is None or nickname is None:
            batch = await self.wg.get_accounts_info_batch(
                realm,
                [account_id],
                fields="account_id,nickname,last_battle_time,hidden_profile",
                priority=PRIORITY_POLLER,
            )
            info = batch.get(account_id)
            if not info:
                return []
            if info.get("hidden_profile"):
                self.repo.update_tracked_account_poll_state(
                    realm=realm, account_id=account_id, hidden_profile=True
                )
                deleter = getattr(self.repo, "delete_account_stats_cache", None)
                if callable(deleter):
                    await asyncio.to_thread(deleter, realm, account_id)
                return []
            nickname = str(info.get("nickname") or tracked.nickname)
            last_battle_time = int(info.get("last_battle_time") or 0)

        fetch_started_at = int(time.time())
        try:
            clan = await self.wg.get_account_clan(realm, account_id, priority=PRIORITY_POLLER)
        except WGApiError as exc:
            logger.warning(
                "Clan lookup failed during poll for {}:{} ({}); keeping cached clan",
                realm,
                account_id,
                exc,
            )
            clan = None
        clan_id = int(clan["clan_id"]) if clan and clan.get("clan_id") else tracked.clan_id
        clan_tag = str(clan["tag"]) if clan and clan.get("tag") else tracked.clan_tag

        raw_ships = await self.wg.get_account_ships_stats(realm, account_id, priority=PRIORITY_POLLER)
        new_snapshots = {
            int(entry["ship_id"]): compact_ship_snapshot(entry)
            for entry in raw_ships
            if entry.get("ship_id")
        }

        today_str = datetime.now(tz=UTC).strftime("%Y-%m-%d")
        old_snapshots = self.repo.get_ship_snapshots(realm, account_id)

        # First-time seed: record baseline without spamming historical matches
        if not tracked.baseline_seeded or not old_snapshots:
            await asyncio.to_thread(
                self.repo.save_ship_snapshots,
                realm,
                account_id,
                new_snapshots,
                last_battle_time=last_battle_time,
                old_snapshots=None,
                nickname=nickname,
                clan_id=clan_id,
                clan_tag=clan_tag,
                mark_seeded=True,
                daily_snapshot_date=today_str,
            )
            cache_updater = getattr(self.repo, "update_account_stats_cache_ships", None)
            if callable(cache_updater):
                await asyncio.to_thread(
                    cache_updater,
                    realm,
                    account_id,
                    ships_stats=raw_ships,
                    clan=clan,
                    update_clan=clan is not None,
                    last_battle_time=last_battle_time,
                    nickname=nickname,
                    fetched_at=fetch_started_at,
                )
            logger.info("Seeded baseline snapshot for {}:{} ({})", realm, account_id, nickname)
            return []

        ships_meta = self.repo.get_ships_map(list(new_snapshots.keys()))
        expected_map = self.repo.get_pr_expected_map()

        deltas = compute_ship_deltas(
            realm=realm,
            account_id=account_id,
            nickname=nickname,
            clan_tag=clan_tag,
            battle_time=last_battle_time,
            old_snapshots=old_snapshots,
            new_snapshots=new_snapshots,
            ships_meta=ships_meta,
            expected_map=expected_map,
        )

        # WG /account/info last_battle_time (battle START time) can advance 5-30s before /ships/stats reflects it.
        # Because a normal 5-20m battle finishes with (now - last_battle_time) around 300-1350s, use
        # first_seen_at (when the poller first observed the new last_battle_time) to retry ~3x (45s) before
        # advancing the watermark for untracked modes (Co-op/Ops/Brawl/Clan).
        if not deltas and last_battle_time > tracked.last_battle_time:
            now_f = time.time()
            battle_age_s = now_f - last_battle_time
            if first_seen_at is not None:
                seen_age_s = now_f - first_seen_at
                is_fresh_lag = 0 <= seen_age_s < 45 and 0 <= battle_age_s < 2100
            else:
                is_fresh_lag = 0 <= battle_age_s < 90
            if is_fresh_lag:
                raise ShipsStatsLagError(
                    f"WG ships/stats lagging behind last_battle_time for {realm}:{account_id}"
                )

        cache_updater = getattr(self.repo, "update_account_stats_cache_ships", None)
        if callable(cache_updater):
            await asyncio.to_thread(
                cache_updater,
                realm,
                account_id,
                ships_stats=raw_ships,
                clan=clan,
                update_clan=clan is not None,
                last_battle_time=last_battle_time,
                nickname=nickname,
                fetched_at=fetch_started_at,
            )

        outcomes = await asyncio.to_thread(
            self.repo.commit_player_poll_and_coalesce,
            realm=realm,
            account_id=account_id,
            new_snapshots=new_snapshots,
            old_snapshots=old_snapshots,
            deltas=deltas,
            last_battle_time=last_battle_time,
            nickname=nickname,
            clan_id=clan_id,
            clan_tag=clan_tag,
            daily_snapshot_date=today_str,
            time_tolerance_s=self.settings.squad_time_tolerance_seconds,
            recheck_delay_s=self.settings.squad_recheck_delay_seconds,
            finalize_delay_s=self.settings.squad_finalize_delay_seconds,
            enqueue_jobs=True,
        )

        group_ids: list[int] = []
        for delta, outcome in zip(deltas, outcomes, strict=True):
            group_ids.append(outcome.match_group_id)
            logger.info(
                "Recorded battle {}:{} ({}) {} dmg={} pr={:.0f} -> group #{} (members={}/{}, finalized={})",
                realm,
                account_id,
                nickname,
                delta.battle_type,
                delta.damage_delta,
                delta.pr_value,
                outcome.match_group_id,
                outcome.member_count,
                outcome.expected_div_size,
                outcome.finalized_immediately,
            )
        return group_ids
