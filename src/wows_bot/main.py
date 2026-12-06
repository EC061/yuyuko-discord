"""Application entrypoint for wows-discord-bot & embedded Desktop API server."""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import logging
import signal
import sqlite3
import sys
import time

import discord
import uvicorn
from loguru import logger

from wows_bot.api.app import ApiContainer, create_api_app
from wows_bot.bot.discord_bot import WoWSDiscordBot
from wows_bot.clients.pr_source import PRSourceClient
from wows_bot.clients.wg_api import WGApiClient
from wows_bot.clients.yuyuko_rank import YuyukoRankClient
from wows_bot.config import Settings
from wows_bot.db.accounts_repo import AccountsRepository
from wows_bot.db.history_compaction import compact_existing_history
from wows_bot.db.repository import Repository
from wows_bot.db.schema import DatabaseManager
from wows_bot.db.wg_auth_repo import WgAuthRepository
from wows_bot.i18n import I18n
from wows_bot.services import econ_items
from wows_bot.services.auth import AuthService
from wows_bot.services.events import EventBus
from wows_bot.services.festive.service import FestiveService
from wows_bot.services.llm_summary import LLMSummaryService
from wows_bot.services.mailer import MailerService
from wows_bot.services.poller import PollerService
from wows_bot.services.queries import QueryService
from wows_bot.services.radar import RadarService
from wows_bot.services.renderer import CardRenderer
from wows_bot.services.wg_auth import WgAuthService
from wows_bot.services.worker import WorkerRunner


class _InterceptHandler(logging.Handler):
    """Forward stdlib logging (discord.py / uvicorn) to Loguru without leaking secrets."""

    def emit(self, record: logging.LogRecord) -> None:
        try:
            level: str | int = logger.level(record.levelname).name
        except ValueError:
            level = record.levelno
        logger.opt(depth=6, exception=record.exc_info).log(level, record.getMessage())


def _configure_logging(level: str) -> None:
    logger.remove()
    # diagnose=False prevents local variable values (e.g. tokens/keys) from appearing in tracebacks!
    logger.add(sys.stderr, level=level, diagnose=False, backtrace=False)
    logging.basicConfig(handlers=[_InterceptHandler()], level=logging.WARNING, force=True)
    logging.getLogger("discord").setLevel(logging.INFO)
    logging.getLogger("uvicorn.error").setLevel(logging.INFO)
    # Never log httpx request URLs (which contain WG application_id query params)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)


def _run_healthcheck(settings: Settings) -> int:
    """Lightweight read-only SQLite healthcheck (never runs DDL or acquires write locks)."""
    db_path = settings.resolved_db_path
    if not db_path.exists():
        return 1
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=3.0)
        try:
            mode = conn.execute("PRAGMA journal_mode").fetchone()
            if not mode or str(mode[0]).lower() != "wal":
                return 1
            if settings.workers_enabled:
                row = conn.execute("SELECT updated_at FROM metadata WHERE key = 'heartbeat'").fetchone()
                if row is not None and (time.time() - int(row[0])) > 180:
                    return 1
        finally:
            conn.close()
        return 0
    except sqlite3.Error:
        return 1


async def run_app(settings: Settings) -> None:
    _configure_logging(settings.log_level)

    run_discord = settings.discord_enabled and bool(settings.discord_bot_token.strip())
    run_api = settings.api_enabled
    if not run_discord and not run_api:
        raise RuntimeError("Either DISCORD_BOT_TOKEN (with DISCORD_ENABLED=true) or API_ENABLED=true is required")

    dbm = DatabaseManager(
        settings.resolved_db_path, settings.honker_watch_interval_ms, compact_history=settings.compact_history
    ).open()
    repo = Repository(dbm)
    accounts_repo = AccountsRepository(dbm)
    i18n = I18n(settings.locales_dir, default_lang=settings.default_language)
    wg = WGApiClient(settings.wg_application_id)
    pr_client = PRSourceClient(
        settings.wows_numbers_pr_url,
        fallback_file=settings.templates_dir / "pr_expected_fallback.json",
    )
    yuyuko_rank = YuyukoRankClient(
        settings.yuyuko_api_base,
        enabled=settings.enable_yuyuko_ship_rank,
    )
    queries = QueryService(repo=repo, wg=wg, yuyuko_rank=yuyuko_rank, accounts_repo=accounts_repo)
    events = EventBus()
    mailer = MailerService(settings)
    auth = AuthService(settings, accounts_repo, mailer)
    radar = RadarService(
        repo,
        accounts_repo,
        wg,
        events,
        default_guild_id=settings.default_guild_id,
        constants_cache_dir=settings.data_dir / "wows_constants",
        enable_vortex_xp_sampling=True,
    )
    renderer = CardRenderer(settings, i18n)
    wg_auth_repo = WgAuthRepository(dbm, origin=settings.wg_auth_origin)

    bot_holder: list[WoWSDiscordBot | None] = [None]

    async def _send_discord_dm(discord_user_id: str, content: str) -> None:
        cur = bot_holder[0]
        if cur is None or not cur.is_gateway_healthy():
            return
        try:
            user = cur.get_user(int(discord_user_id)) or await cur.fetch_user(int(discord_user_id))
            if user is not None:
                await user.send(content)
        except Exception:
            pass

    wg_auth = WgAuthService(
        settings=settings,
        wg_repo=wg_auth_repo,
        wg=wg,
        events=events,
        dm_notifier=_send_discord_dm,
    )
    festive = FestiveService(repo=repo, wg=wg, wg_auth=wg_auth)
    llm_summary = LLMSummaryService(
        enabled=settings.llm_summary_enabled,
        base_url=settings.llm_base_url,
        api_key=settings.llm_api_key,
        model=settings.llm_model,
        timeout_seconds=settings.llm_timeout_seconds,
        max_concurrency=settings.llm_max_concurrency,
        temperature=settings.llm_temperature,
        reasoning_effort=settings.llm_reasoning_effort,
        max_tokens=settings.llm_max_tokens,
        job_deadline_seconds=settings.llm_job_deadline_seconds,
    )

    def _build_bot() -> WoWSDiscordBot:
        return WoWSDiscordBot(
            settings=settings,
            repo=repo,
            wg=wg,
            yuyuko_rank=yuyuko_rank,
            renderer=renderer,
            i18n=i18n,
            queries=queries,
            accounts_repo=accounts_repo,
            wg_auth=wg_auth,
            festive=festive,
        )

    if run_discord:
        bot_holder[0] = _build_bot()

    async def deliver_image(channel_id: str, image_bytes: bytes, filename: str) -> str | None:
        cur = bot_holder[0]
        if cur is None or not cur.is_gateway_healthy():
            raise RuntimeError("discord_gateway_unavailable")
        return await cur.deliver_image(channel_id, image_bytes, filename)

    def is_discord_healthy() -> bool:
        cur = bot_holder[0]
        return cur.is_gateway_healthy() if cur is not None else False

    await renderer.start()
    worker: WorkerRunner | None = None
    if settings.workers_enabled:
        poller = PollerService(settings, repo, wg, pr_client)
        worker = WorkerRunner(
            settings=settings,
            repo=repo,
            poller=poller,
            renderer=renderer,
            deliver_image=deliver_image,
            is_gateway_healthy=is_discord_healthy,
            accounts_repo=accounts_repo,
            radar=radar,
            events=events,
            llm_summary=llm_summary,
        )
        worker.start()
        repo.touch_heartbeat("ready")
    else:
        logger.info("Background workers disabled (WORKERS_ENABLED=false); running as API-only replica")

    shutdown_event = asyncio.Event()
    uvicorn_server: uvicorn.Server | None = None

    def _request_shutdown() -> None:
        shutdown_event.set()
        if uvicorn_server is not None:
            uvicorn_server.should_exit = True
        cur = bot_holder[0]
        if cur is not None and not cur.is_closed():
            asyncio.create_task(cur.close())

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        with contextlib.suppress(NotImplementedError):
            loop.add_signal_handler(sig, _request_shutdown)

    # Explicit independent component supervision (never cancels sibling components on error)
    aux_tasks: list[asyncio.Task[None]] = []
    supervised_tasks: list[asyncio.Task[None]] = []

    if run_api:
        def _health_extra() -> dict[str, str]:
            return {
                "worker": (
                    "disabled"
                    if worker is None
                    else ("ok" if worker.is_healthy() else "degraded")
                ),
                "discord": (
                    "disabled"
                    if not run_discord
                    else ("ok" if is_discord_healthy() else "degraded")
                ),
            }

        api_container = ApiContainer(
            settings=settings,
            repo=repo,
            accounts=accounts_repo,
            auth=auth,
            queries=queries,
            radar=radar,
            events=events,
            renderer=renderer,
            health_provider=_health_extra,
            wg_auth=wg_auth,
            festive=festive,
            llm_summary=llm_summary,
        )
        api_app = create_api_app(api_container)
        uv_config = uvicorn.Config(
            app=api_app,
            host=settings.api_host,
            port=settings.api_port,
            proxy_headers=True,
            forwarded_allow_ips=settings.api_forwarded_allow_ips,
            access_log=False,
            log_config=None,
        )
        uvicorn_server = uvicorn.Server(uv_config)
        # Prevent uvicorn from overwriting our unified signal handlers
        uvicorn_server.install_signal_handlers = lambda: None  # type: ignore[method-assign]

        async def _run_api_supervised() -> None:
            while not shutdown_event.is_set():
                try:
                    logger.info("Starting embedded Desktop API on {}:{}", settings.api_host, settings.api_port)
                    await uvicorn_server.serve()
                    break
                except asyncio.CancelledError:
                    raise
                except (Exception, SystemExit) as exc:
                    logger.error("API server stopped ({}); retrying in 5s", type(exc).__name__)
                    with contextlib.suppress(TimeoutError):
                        await asyncio.wait_for(shutdown_event.wait(), timeout=5.0)

        supervised_tasks.append(asyncio.create_task(_run_api_supervised(), name="api-server"))
        # In-game names for economy bonus items in post-game breakdowns (Vortex catalog, refreshed daily).
        # Auxiliary: not supervised, so it never keeps the process alive; cancelled on shutdown.
        aux_tasks.append(
            asyncio.create_task(econ_items.refresh_loop(repo.db, shutdown_event), name="econ-item-names")
        )

    if wg_auth.enabled and not settings.workers_enabled and settings.wg_auth_origin == "prod":
        logger.warning(
            "WG_OPENID_ENABLED=true with WORKERS_ENABLED=false and WG_AUTH_ORIGIN=prod — "
            "if this is a shared-DB staging replica, set WG_AUTH_ORIGIN=staging and WG_AUTH_MAINTENANCE_ENABLED=false!"
        )

    if wg_auth.enabled and settings.resolved_wg_auth_maintenance_enabled:
        supervised_tasks.append(
            asyncio.create_task(wg_auth.maintenance_loop(shutdown_event), name="wg-auth-maintenance")
        )

    if run_discord:
        async def _run_discord_supervised() -> None:
            backoff = 10.0
            while not shutdown_event.is_set():
                cur = bot_holder[0] or _build_bot()
                bot_holder[0] = cur
                try:
                    await cur.start(settings.discord_bot_token)
                    break
                except asyncio.CancelledError:
                    raise
                except (discord.LoginFailure, discord.PrivilegedIntentsRequired) as exc:
                    logger.error("Fatal Discord auth/intent error ({}); stopping Discord component", type(exc).__name__)
                    break
                except Exception as exc:
                    logger.exception("Discord bot stopped ({}); recreating client in {}s", type(exc).__name__, int(backoff))
                    with contextlib.suppress(Exception):
                        await cur.close()
                    bot_holder[0] = None
                    with contextlib.suppress(TimeoutError):
                        await asyncio.wait_for(shutdown_event.wait(), timeout=backoff)
                    backoff = min(60.0, backoff * 1.5)

        supervised_tasks.append(asyncio.create_task(_run_discord_supervised(), name="discord-bot"))

    try:
        if supervised_tasks:
            await asyncio.gather(*supervised_tasks, return_exceptions=True)
    finally:
        shutdown_event.set()
        for t in aux_tasks:
            t.cancel()
        if aux_tasks:
            await asyncio.gather(*aux_tasks, return_exceptions=True)
        if uvicorn_server is not None:
            uvicorn_server.should_exit = True
        cur = bot_holder[0]
        if cur is not None and not cur.is_closed():
            with contextlib.suppress(Exception):
                await cur.close()
        if worker is not None:
            await worker.stop()
        await wg_auth.cancel_background_tasks()
        await queries.cancel_background_tasks()
        await festive.cancel_background_tasks()
        await renderer.close()
        await auth.aclose()
        await llm_summary.aclose()
        await wg.aclose()
        await pr_client.aclose()
        await yuyuko_rank.aclose()
        dbm.close()


def cli() -> None:
    parser = argparse.ArgumentParser(description="Self-hosted WoWS Discord Bot & Desktop API")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--healthcheck", action="store_true", help="Verify SQLite WAL + heartbeat")
    mode.add_argument("--compact-history", action="store_true", help="Compact existing player and match history")
    args = parser.parse_args()

    settings = Settings()
    if args.healthcheck:
        sys.exit(_run_healthcheck(settings))
    if args.compact_history:
        if not settings.compact_history:
            parser.error("--compact-history requires COMPACT_HISTORY=true")
        dbm = DatabaseManager(
            settings.resolved_db_path, settings.honker_watch_interval_ms, compact_history=True
        ).open()
        try:
            compact_existing_history(dbm)
        finally:
            dbm.close()
        return

    asyncio.run(run_app(settings))


if __name__ == "__main__":
    cli()
