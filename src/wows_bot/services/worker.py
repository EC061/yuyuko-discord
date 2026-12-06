"""Supervised background Honker queue workers, heartbeat, and credential cleanup."""

from __future__ import annotations

import asyncio
import contextlib
import socket
import time
import uuid
from collections.abc import Awaitable, Callable

from loguru import logger

from wows_bot.config import Settings
from wows_bot.db.accounts_repo import AccountsRepository
from wows_bot.db.repository import Repository
from wows_bot.services.events import EventBus
from wows_bot.services.llm_summary import LLMSummaryService
from wows_bot.services.poller import PollerService, ShipsStatsLagError
from wows_bot.services.radar import RadarService
from wows_bot.services.renderer import CardRenderer
from wows_bot.services.stats_builder import enrich_battle_records_with_scores

DeliverFn = Callable[[str, bytes, str], Awaitable[str | None]]
LivenessFn = Callable[[], bool]


class WorkerRunner:
    """Consumes Honker's wows_poll, wows_match, wows_render, wows_postgame and wows_ai_summary queues."""

    def __init__(
        self,
        settings: Settings,
        repo: Repository,
        poller: PollerService,
        renderer: CardRenderer,
        deliver_image: DeliverFn,
        is_gateway_healthy: LivenessFn | None = None,
        accounts_repo: AccountsRepository | None = None,
        radar: RadarService | None = None,
        events: EventBus | None = None,
        llm_summary: LLMSummaryService | None = None,
    ) -> None:
        self.settings = settings
        self.repo = repo
        self.poller = poller
        self.renderer = renderer
        self.deliver_image = deliver_image
        self.is_gateway_healthy = is_gateway_healthy or (lambda: True)
        self.accounts_repo = accounts_repo
        self.radar = radar
        self.events = events
        self.llm_summary = llm_summary
        self._stop = asyncio.Event()
        self._tasks: list[asyncio.Task] = []
        self._ai_jobs: set[asyncio.Task] = set()
        # Unique per process so honker never treats another replica's/restart's delivery as ours.
        self._ai_worker_id = f"ai-summary-{socket.gethostname()}-{uuid.uuid4().hex[:8]}"

    def is_healthy(self) -> bool:
        return bool(self._tasks) and all(not t.done() for t in self._tasks)

    def start(self) -> None:
        self._stop.clear()
        self._tasks = [
            asyncio.create_task(self._heartbeat_loop(), name="heartbeat"),
            asyncio.create_task(self._periodic_reference_sync(), name="periodic-ref-sync"),
            asyncio.create_task(self._periodic_realm_poll(), name="periodic-realm-poll"),
            asyncio.create_task(self._supervise("worker-poll", self._consume_poll_queue), name="worker-poll"),
            asyncio.create_task(self._supervise("worker-match", self._consume_match_queue), name="worker-match"),
            asyncio.create_task(self._supervise("worker-render", self._consume_render_queue), name="worker-render"),
        ]
        if self.radar is not None and self.repo.dbm.postgame_queue is not None:
            self._tasks.append(
                asyncio.create_task(
                    self._supervise("worker-postgame", self._consume_postgame_queue),
                    name="worker-postgame",
                )
            )
        if (
            self.llm_summary is not None
            and self.llm_summary.enabled
            and self.accounts_repo is not None
            and self.repo.dbm.ai_summary_queue is not None
        ):
            self._tasks.append(
                asyncio.create_task(
                    self._supervise("worker-ai-summary", self._consume_ai_summary_queue),
                    name="worker-ai-summary",
                )
            )
        logger.info("Started {} supervised background Honker worker tasks", len(self._tasks))

    async def stop(self) -> None:
        self._stop.set()
        for t in self._tasks:
            t.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks.clear()
        # Cancelled AI jobs are left un-acked: honker redelivers them and the next delivery takes over.
        for t in list(self._ai_jobs):
            t.cancel()
        if self._ai_jobs:
            await asyncio.gather(*self._ai_jobs, return_exceptions=True)
        self._ai_jobs.clear()

    async def _supervise(self, name: str, fn: Callable[[], Awaitable[None]]) -> None:
        while not self._stop.is_set():
            try:
                await fn()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.exception("Consumer '{}' crashed ({}); restarting in 5s", name, type(exc).__name__)
                try:
                    await asyncio.wait_for(self._stop.wait(), timeout=5.0)
                except TimeoutError:
                    continue

    async def _heartbeat_loop(self) -> None:
        while not self._stop.is_set():
            try:
                workers_alive = all(not t.done() for t in self._tasks)
                if workers_alive and (self.settings.api_enabled or self.is_gateway_healthy()):
                    status = "ok" if self.is_gateway_healthy() else "degraded_discord"
                    await asyncio.to_thread(self.repo.touch_heartbeat, status)
            except Exception as exc:
                logger.warning("Heartbeat write failed: {}", type(exc).__name__)
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=30.0)
            except TimeoutError:
                continue

    async def _periodic_reference_sync(self) -> None:
        while not self._stop.is_set():
            try:
                await self.poller.sync_reference_data()
                if self.accounts_repo is not None:
                    await asyncio.to_thread(self.accounts_repo.prune_expired_credentials)
            except Exception as exc:
                logger.warning("Reference data sync or credential cleanup failed: {}", exc)
            try:
                await asyncio.to_thread(
                    self.repo.recompute_rating_baselines_from_scores,
                    since_ts=int(time.time()) - 180 * 86400,
                )
            except Exception as exc:
                logger.warning("Rating baseline refresh failed: {}", exc)
            try:
                await self._sample_vortex_ship_baselines(limit=10)
            except Exception as exc:
                logger.warning("Vortex ship XP baseline sampling failed: {}", exc)
            try:
                pruned = await asyncio.to_thread(self.repo.prune_daily_snapshots)
                if pruned:
                    logger.info("Pruned {} daily snapshots past retention", pruned)
            except Exception as exc:
                logger.warning("Daily snapshot pruning failed: {}", exc)
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=6 * 3600)
            except TimeoutError:
                continue

    async def _sample_vortex_ship_baselines(self, *, limit: int = 10) -> None:
        if self.accounts_repo is None:
            return
        fetch_fn = getattr(getattr(self.poller, "wg", None), "fetch_vortex_account_ships_pvp", None)
        if fetch_fn is None:
            return
        candidates = await asyncio.to_thread(self.accounts_repo.list_vortex_sample_candidates, limit=limit)
        if not candidates:
            return
        total_ships = 0
        sampled_accounts = 0
        for realm, account_id in candidates:
            if self._stop.is_set():
                break
            try:
                samples = await fetch_fn(realm, account_id)
                if samples:
                    await asyncio.to_thread(self.accounts_repo.record_ship_population_samples, samples)
                    total_ships += len(samples)
                await asyncio.to_thread(self.accounts_repo.mark_vortex_accounts_sampled, realm, [account_id])
                sampled_accounts += 1
            except Exception as exc:
                logger.debug("Vortex XP sample skipped for {}:{}: {}", realm, account_id, type(exc).__name__)
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._stop.wait(), timeout=0.25)
        if sampled_accounts:
            logger.info(
                "Vortex single-ship XP sampling updated {} ship entries from {} accounts",
                total_ships,
                sampled_accounts,
            )

    async def _periodic_realm_poll(self) -> None:
        try:
            await asyncio.wait_for(self._stop.wait(), timeout=5)
            return
        except TimeoutError:
            pass

        while not self._stop.is_set():
            try:
                count = await self.poller.poll_all_realms()
                if count:
                    logger.debug("Enqueued {} player diff jobs", count)
            except Exception as exc:
                logger.warning("Periodic realm poll failed: {}", exc)
            try:
                await asyncio.wait_for(
                    self._stop.wait(),
                    timeout=max(15, self.settings.poll_interval_seconds),
                )
            except TimeoutError:
                continue

    async def _maybe_defer_incomplete_group(self, mg_id: int, *, allow_final_recheck: bool) -> str | None:
        """Return deferral reason ('inflight' | 'rechecked') if an incomplete division has a lagging squadmate."""
        group = self.repo.get_match_group_with_records(mg_id)
        if not group or group["status"] != "collecting":
            return None
        member_ids = {int(r["account_id"]) for r in group["records"]}
        expected_div = int(group["expected_div_size"])
        if len(member_ids) >= expected_div:
            return None
        age_s = int(time.time()) - int(group["created_at"])
        if age_s >= 150:
            return None

        realm = group["realm"]
        missing_related: set[int] = set()
        for aid in member_ids:
            missing_related.update(self.repo.list_related_tracked_account_ids(realm, aid))
        missing_related -= member_ids
        if not missing_related:
            return None

        if any(
            self.poller.has_in_flight_diff(realm, aid) or self.poller.has_pending_retry(realm, aid)
            for aid in missing_related
        ):
            logger.info(
                "Deferring finalize for match_group #{} ({}/{}): related squadmate diff still in flight",
                mg_id,
                len(member_ids),
                expected_div,
            )
            return "inflight"

        if allow_final_recheck:
            enqueued = await self.poller.poll_realm(realm, only_account_ids=missing_related)
            if enqueued > 0:
                logger.info(
                    "Deferring finalize for match_group #{} ({}/{}): final recheck enqueued {} squadmate diff(s)",
                    mg_id,
                    len(member_ids),
                    expected_div,
                    enqueued,
                )
                return "rechecked"
            # Re-check after awaiting poll_realm in case periodic poll queued a squadmate concurrently.
            if any(
                self.poller.has_in_flight_diff(realm, aid) or self.poller.has_pending_retry(realm, aid)
                for aid in missing_related
            ):
                logger.info(
                    "Deferring finalize for match_group #{} ({}/{}): squadmate diff queued concurrently",
                    mg_id,
                    len(member_ids),
                    expected_div,
                )
                return "inflight"
        return None

    async def _consume_poll_queue(self) -> None:
        q = self.repo.dbm.poll_queue
        assert q is not None
        async for job in q.claim("poll-worker", idle_poll_s=1.0):
            if self._stop.is_set():
                break
            payload = job.payload or {}
            try:
                if payload.get("type") == "fetch_player_diff":
                    realm = payload["realm"]
                    aid = int(payload["account_id"])
                    await self.poller.process_player_diff(
                        realm,
                        aid,
                        nickname=payload.get("nickname"),
                        last_battle_time=payload.get("last_battle_time"),
                        first_seen_at=(
                            int(payload["first_seen_at"])
                            if payload.get("first_seen_at") is not None
                            else None
                        ),
                    )
                    self.poller.clear_retry_pending(realm, aid)
                job.ack()
            except ShipsStatsLagError as exc:
                if payload.get("type") == "fetch_player_diff":
                    self.poller.mark_retry_pending(payload["realm"], int(payload["account_id"]), 18.0)
                logger.info("poll job #{} delayed due to WG ships/stats lag: {}", job.id, exc)
                job.retry(12, "wg_ships_stats_lag")
            except Exception as exc:
                if payload.get("type") == "fetch_player_diff":
                    self.poller.mark_retry_pending(payload["realm"], int(payload["account_id"]), 20.0)
                logger.warning("poll job #{} failed ({}): {}", job.id, type(exc).__name__, exc)
                job.retry(15, type(exc).__name__)

    async def _consume_match_queue(self) -> None:
        q = self.repo.dbm.match_queue
        assert q is not None
        async for job in q.claim("match-worker", idle_poll_s=1.0):
            if self._stop.is_set():
                break
            payload = job.payload or {}
            try:
                jtype = payload.get("type")
                if jtype == "fast_squad_recheck":
                    realm = payload["realm"]
                    src_aid = payload.get("source_account_id") or payload.get("exclude_account_id")
                    if src_aid is not None:
                        related = self.repo.list_related_tracked_account_ids(realm, int(src_aid))
                        if related:
                            await self.poller.poll_realm(realm, only_account_ids=set(related))
                elif jtype == "finalize_match_group":
                    mg_id = int(payload["match_group_id"])
                    prev_rechecked = bool(payload.get("final_recheck_done"))
                    defer_reason = await self._maybe_defer_incomplete_group(
                        mg_id,
                        allow_final_recheck=not prev_rechecked,
                    )
                    if defer_reason is not None:
                        q.enqueue(
                            {
                                "type": "finalize_match_group",
                                "match_group_id": mg_id,
                                "final_recheck_done": prev_rechecked or defer_reason == "rechecked",
                            },
                            delay=15.0,
                        )
                        job.ack()
                        continue
                    finalized = self.repo.finalize_match_group(mg_id, enqueue_render=True)
                    logger.debug("Delayed finalize match_group #{} -> {}", mg_id, finalized)
                    if finalized and self.events is not None:
                        self.events.publish_all({"type": "feed.new_match", "match_group_id": mg_id})
                job.ack()
            except Exception as exc:
                logger.warning("match job #{} failed ({}): {}", job.id, type(exc).__name__, exc)
                job.retry(10, type(exc).__name__)

    async def _consume_postgame_queue(self) -> None:
        q = self.repo.dbm.postgame_queue
        assert q is not None and self.radar is not None
        async for job in q.claim("postgame-worker", idle_poll_s=1.0):
            if self._stop.is_set():
                break
            payload = job.payload or {}
            try:
                if payload.get("type") == "poll_postgame":
                    await self.radar.process_postgame_poll(
                        str(payload["match_id"]),
                        attempt=int(payload.get("attempt") or 0),
                        lang=str(payload.get("lang") or self.settings.default_language),
                        single_shot=bool(payload.get("single_shot", False)),
                    )
                job.ack()
            except Exception as exc:
                logger.warning("postgame job #{} failed ({}): {}", job.id, type(exc).__name__, exc)
                job.retry(20, type(exc).__name__)

    async def _consume_ai_summary_queue(self) -> None:
        q = self.repo.dbm.ai_summary_queue
        assert q is not None and self.llm_summary is not None
        slots = asyncio.Semaphore(max(1, int(self.settings.llm_max_concurrency)))
        while not self._stop.is_set():
            await slots.acquire()  # only claim a job when there is capacity to run it
            # A unique honker owner per claim: with one shared id, a stale delivery's ack/heartbeat
            # would also act on a redelivery of the same job claimed by this process.
            owner = f"{self._ai_worker_id}-{uuid.uuid4().hex[:8]}"
            try:
                job = await asyncio.to_thread(q.claim_one, owner)
            except BaseException:
                slots.release()
                raise
            if job is None:
                slots.release()
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(self._stop.wait(), timeout=1.0)
                continue
            task = asyncio.create_task(self._run_ai_summary_job(job, slots), name=f"ai-summary-job-{job.id}")
            self._ai_jobs.add(task)
            task.add_done_callback(self._ai_jobs.discard)

    async def _run_ai_summary_job(self, job: object, slots: asyncio.Semaphore) -> None:
        assert self.llm_summary is not None
        lost = asyncio.Event()

        async def _heartbeat() -> None:
            # Keep honker visibility short (so a crash redelivers quickly, while the DB execution lease is
            # still live) but extended for as long as this delivery runs; stop if ownership is lost.
            while True:
                try:
                    ok = await asyncio.to_thread(job.heartbeat, 60)  # type: ignore[attr-defined]
                except Exception as exc:
                    logger.warning("ai summary job heartbeat failed: {}", exc)
                    ok = True
                if not ok:
                    lost.set()
                    return
                await asyncio.sleep(20)

        hb = asyncio.create_task(_heartbeat())
        run = asyncio.create_task(
            self.llm_summary.run_queued_job(
                job.payload or {},  # type: ignore[attr-defined]
                accounts_repo=self.accounts_repo,
                events=self.events,
                attempt=int(job.attempts or 1),  # type: ignore[attr-defined]
                max_attempts=int(job.max_attempts or 1),  # type: ignore[attr-defined]
            )
        )
        lost_wait = asyncio.create_task(lost.wait())
        try:
            done, _ = await asyncio.wait({run, lost_wait}, return_when=asyncio.FIRST_COMPLETED)
            if run not in done:
                run.cancel()
                logger.warning("ai summary job #{} lost its honker claim; abandoning this delivery", job.id)  # type: ignore[attr-defined]
                return
            try:
                action, delay = run.result()
            except Exception as exc:
                logger.warning("ai summary job #{} failed ({}): {}", job.id, type(exc).__name__, exc)  # type: ignore[attr-defined]
                await asyncio.to_thread(job.retry, 30, type(exc).__name__)  # type: ignore[attr-defined]
                return
            if action == "retry":
                await asyncio.to_thread(job.retry, int(delay), "transient_llm")  # type: ignore[attr-defined]
            else:
                await asyncio.to_thread(job.ack)  # type: ignore[attr-defined]
        finally:
            for t in (hb, lost_wait, run):
                if not t.done():
                    t.cancel()
            await asyncio.gather(hb, lost_wait, run, return_exceptions=True)
            slots.release()

    async def _consume_render_queue(self) -> None:
        q = self.repo.dbm.render_queue
        assert q is not None
        async for job in q.claim("render-worker", idle_poll_s=1.0):
            if self._stop.is_set():
                break
            payload = job.payload or {}
            try:
                if payload.get("type") == "render_and_post":
                    await self._handle_render_and_post(int(payload["match_group_id"]))
                job.ack()
            except Exception as exc:
                logger.warning("render job #{} failed ({}): {}", job.id, type(exc).__name__, exc)
                job.retry(20, type(exc).__name__)

    async def _handle_render_and_post(self, match_group_id: int) -> None:
        group = self.repo.get_match_group_with_records(match_group_id)
        if not group or not group["records"]:
            return

        targets = self.repo.get_target_channels_for_match_group(match_group_id)
        if not targets:
            logger.debug("match_group #{} has no subscribed auto-post channels", match_group_id)
            return

        ship_ids = [r["ship_id"] for r in group["records"]]
        ships_meta = self.repo.get_ships_map(ship_ids)
        expected_map = self.repo.get_pr_expected_map()
        pop_baselines = (
            self.accounts_repo.get_ship_population_baselines()
            if self.accounts_repo is not None
            else None
        )
        fallback_anchor = int(group.get("battle_time") or group.get("detected_at") or 0) or None
        enrich_battle_records_with_scores(
            group["records"],
            repo=self.repo,
            accounts_repo=self.accounts_repo,
            expected_map=expected_map,
            ships_meta=ships_meta,
            population_baselines=pop_baselines,
            fallback_anchor_time=fallback_anchor,
        )

        # Render BEFORE claiming delivery slots so a Chromium failure NEVER strands a slot in 'sending'
        rendered_by_lang: dict[str, bytes] = {}
        langs_needed = {
            self.repo.resolve_language(guild_id=gid, fallback=self.settings.default_language)
            for gid, _ in targets
        }
        for lang in langs_needed:
            rendered_by_lang[lang] = await self.renderer.render_match_group(group, ships_meta, lang=lang)

        filename = f"match_{match_group_id}.{self.settings.image_file_ext}"
        failures: list[Exception] = []

        # Deliver independently per channel so one broken destination never blocks other channels
        for guild_id, channel_id in targets:
            if not self.repo.claim_delivery_slot(match_group_id, channel_id, lease_seconds=180):
                continue
            lang = self.repo.resolve_language(guild_id=guild_id, fallback=self.settings.default_language)
            try:
                msg_id = await self.deliver_image(channel_id, rendered_by_lang[lang], filename)
                self.repo.mark_delivery_result(
                    match_group_id, channel_id, success=True, message_id=msg_id
                )
                logger.info(
                    "Posted match_group #{} ({} players) to channel {} (msg={})",
                    match_group_id,
                    len(group["records"]),
                    channel_id,
                    msg_id,
                )
            except Exception as exc:
                is_unknown_channel = (
                    getattr(exc, "status", None) == 404 and getattr(exc, "code", None) == 10003
                )
                if is_unknown_channel:
                    self.repo.mark_delivery_result(
                        match_group_id, channel_id, success=False, error="UnknownChannel"
                    )
                    disabled = self.repo.disable_subscriptions_for_channel(channel_id)
                    logger.warning(
                        "Discord channel {} (guild={}) no longer exists (404/10003) while posting "
                        "match_group #{}; disabled {} stale subscription(s) and skipped retry",
                        channel_id,
                        guild_id,
                        match_group_id,
                        disabled,
                    )
                    continue
                logger.warning(
                    "Failed to post match_group #{} to guild={} channel={} ({}): {}",
                    match_group_id,
                    guild_id,
                    channel_id,
                    type(exc).__name__,
                    exc,
                )
                self.repo.mark_delivery_result(
                    match_group_id, channel_id, success=False, error=type(exc).__name__
                )
                failures.append(exc)

        if failures:
            raise failures[0]
