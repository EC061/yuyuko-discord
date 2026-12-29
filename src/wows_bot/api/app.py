"""FastAPI application factory, auth dependencies, healthcheck, and WebSocket hub."""

from __future__ import annotations

import asyncio
import contextlib
import re
from dataclasses import dataclass
from typing import Any

from fastapi import (
    Depends,
    FastAPI,
    Header,
    HTTPException,
    Request,
    WebSocket,
    WebSocketDisconnect,
    status,
)
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from loguru import logger

from wows_bot.config import Settings
from wows_bot.db.accounts_repo import AccountAuthError, AccountsRepository, AppAccount
from wows_bot.db.repository import Repository
from wows_bot.services.auth import AuthService
from wows_bot.services.events import EventBus
from wows_bot.services.festive.service import FestiveService
from wows_bot.services.llm_summary import LLMSummaryService
from wows_bot.services.queries import QueryService
from wows_bot.services.radar import RadarService
from wows_bot.services.renderer import CardRenderer
from wows_bot.services.wg_auth import WgAuthService
from wows_bot.version import get_backend_version


@dataclass
class ApiContainer:
    settings: Settings
    repo: Repository
    accounts: AccountsRepository
    auth: AuthService
    queries: QueryService
    radar: RadarService
    events: EventBus
    renderer: CardRenderer | None = None
    health_provider: Any = None
    wg_auth: WgAuthService | None = None
    festive: FestiveService | None = None
    llm_summary: LLMSummaryService | None = None


def get_container(request: Request) -> ApiContainer:
    return request.app.state.container


def get_client_ip(request: Request) -> str:
    if request.client and request.client.host:
        return str(request.client.host)
    return "unknown"


def get_current_account_with_session(
    authorization: str | None = Header(default=None),
    container: ApiContainer = Depends(get_container),
) -> tuple[AppAccount, str | None]:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="missing_bearer_token")
    token = authorization[7:].strip()
    try:
        return container.auth.verify_access_token_with_session(token)
    except AccountAuthError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=str(exc)) from exc


def get_current_account(
    authorization: str | None = Header(default=None),
    container: ApiContainer = Depends(get_container),
) -> AppAccount:
    account, _ = get_current_account_with_session(authorization, container)
    return account


def get_approved_account_with_session(
    pair: tuple[AppAccount, str | None] = Depends(get_current_account_with_session),
) -> tuple[AppAccount, str | None]:
    account, fam = pair
    if not account.is_approved:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="account_pending_approval",
        )
    return account, fam


def get_approved_account(
    pair: tuple[AppAccount, str | None] = Depends(get_approved_account_with_session),
) -> AppAccount:
    return pair[0]


def get_admin_account(
    account: AppAccount = Depends(get_current_account),
    container: ApiContainer = Depends(get_container),
) -> AppAccount:
    if not container.auth.is_effective_admin(account):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="admin_required")
    return account


DEFAULT_MAX_BODY_BYTES = 64 * 1024
REPLAY_TIMELINE_MAX_BODY_BYTES = 128 * 1024
REPLAY_RESULTS_MAX_BODY_BYTES = 4 * 1024 * 1024
_REPLAY_RESULTS_PATH_RE = re.compile(r"^/api/v1/radar/matches/[^/]+/replay-results/?$")
_REPLAY_TIMELINE_PATH_RE = re.compile(r"^/api/v1/radar/matches/[^/]+/replay-timeline/?$")


class _RequestBodyTooLarge(HTTPException):
    """Internal signal raised when a streamed HTTP request body exceeds its byte cap."""

    def __init__(self) -> None:
        super().__init__(status_code=413, detail="request_body_too_large")


class RequestBodyLimitMiddleware:
    """Pure ASGI middleware enforcing global 64 KiB body cap (4 MiB for replay-results)."""

    def __init__(
        self,
        app: Any,
        *,
        default_max_bytes: int = DEFAULT_MAX_BODY_BYTES,
        replay_results_max_bytes: int = REPLAY_RESULTS_MAX_BODY_BYTES,
    ) -> None:
        self.app = app
        self.default_max_bytes = default_max_bytes
        self.replay_results_max_bytes = replay_results_max_bytes

    def _limit_for_scope(self, scope: dict[str, Any]) -> int:
        method = str(scope.get("method", "")).upper()
        path = str(scope.get("path", ""))
        if method == "POST" and _REPLAY_RESULTS_PATH_RE.match(path):
            return self.replay_results_max_bytes
        if method == "POST" and _REPLAY_TIMELINE_PATH_RE.match(path):
            return REPLAY_TIMELINE_MAX_BODY_BYTES
        return self.default_max_bytes

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        limit = self._limit_for_scope(scope)
        for name, value in scope.get("headers", ()):
            if name.lower() == b"content-length":
                try:
                    content_length = int(value.decode("ascii").strip())
                except (UnicodeDecodeError, ValueError):
                    response = JSONResponse({"detail": "invalid_content_length"}, status_code=400)
                    await response(scope, receive, send)
                    return
                if content_length < 0:
                    response = JSONResponse({"detail": "invalid_content_length"}, status_code=400)
                    await response(scope, receive, send)
                    return
                if content_length > limit:
                    response = JSONResponse({"detail": "request_body_too_large"}, status_code=413)
                    await response(scope, receive, send)
                    return

        received = 0
        response_started = False

        async def wrapped_receive() -> dict[str, Any]:
            nonlocal received
            message = await receive()
            if message.get("type") == "http.request":
                chunk = message.get("body", b"")
                received += len(chunk)
                if received > limit:
                    raise _RequestBodyTooLarge()
            return message

        async def wrapped_send(message: dict[str, Any]) -> None:
            nonlocal response_started
            if message.get("type") == "http.response.start":
                response_started = True
            await send(message)

        try:
            await self.app(scope, wrapped_receive, wrapped_send)
        except _RequestBodyTooLarge:
            if not response_started:
                response = JSONResponse({"detail": "request_body_too_large"}, status_code=413)
                await response(scope, receive, send)


def create_api_app(container: ApiContainer) -> FastAPI:
    app = FastAPI(
        title="水表警察 / WoWS Stats Police API",
        version=get_backend_version(),
        docs_url=None,
        redoc_url=None,
    )
    app.state.container = container

    app.add_middleware(RequestBodyLimitMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=container.settings.cors_origin_list,
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type"],
    )

    from wows_bot.api.routes_admin import router as admin_router
    from wows_bot.api.routes_auth import router as auth_router
    from wows_bot.api.routes_festive import router as festive_router
    from wows_bot.api.routes_notes import router as notes_router
    from wows_bot.api.routes_parity import router as parity_router
    from wows_bot.api.routes_radar import router as radar_router
    from wows_bot.api.routes_wg_auth import router as wg_auth_router

    app.include_router(auth_router, prefix="/api/v1")
    app.include_router(admin_router, prefix="/api/v1")
    app.include_router(parity_router, prefix="/api/v1")
    app.include_router(radar_router, prefix="/api/v1")
    app.include_router(notes_router, prefix="/api/v1")
    app.include_router(wg_auth_router, prefix="/api/v1")
    app.include_router(festive_router, prefix="/api/v1")

    @app.get("/healthz")
    async def healthz() -> dict[str, Any]:
        db_ok = True
        try:
            container.repo.db.query("SELECT 1 AS ok")
        except Exception:
            db_ok = False
        extra = container.health_provider() if callable(container.health_provider) else {}
        if not db_ok:
            raise HTTPException(status_code=503, detail="database_unhealthy")
        return {
            "status": "ok",
            "db": "ok",
            "api": "ok",
            **extra,
        }

    @app.websocket("/api/v1/ws")
    async def websocket_endpoint(ws: WebSocket) -> None:
        await ws.accept()
        try:
            # First-frame ticket auth (never accepts JWT in query string!)
            raw = await asyncio.wait_for(ws.receive_json(), timeout=10.0)
            if not isinstance(raw, dict) or raw.get("type") != "auth" or not raw.get("ticket"):
                await ws.close(code=4401, reason="missing_auth_ticket")
                return
            try:
                account, family_id = container.auth.consume_ws_ticket(str(raw["ticket"]))
            except AccountAuthError:
                await ws.close(code=4401, reason="invalid_auth_ticket")
                return

            initial_tv = account.token_version

            def _is_ws_authorized() -> bool:
                cur = container.accounts.get_account_by_id(account.id)
                return (
                    cur is not None
                    and cur.is_active
                    and cur.is_approved
                    and cur.token_version == initial_tv
                    and (
                        family_id is None
                        or container.accounts.is_session_family_active(cur.id, family_id)
                    )
                )

            # Subscribe BEFORE re-checking DB state and sending auth.ok so no revocation in flight is missed
            async with container.events.subscribe(account.id) as queue:
                if not _is_ws_authorized():
                    await ws.close(code=4401, reason="session_revoked")
                    return

                await ws.send_json({"type": "auth.ok", "account_id": account.id})

                async def _ping_reader() -> str:
                    last_check = asyncio.get_running_loop().time()
                    recheck_interval = 30.0
                    while True:
                        now = asyncio.get_running_loop().time()
                        remaining = max(0.0, recheck_interval - (now - last_check))
                        try:
                            msg = await asyncio.wait_for(ws.receive_json(), timeout=remaining)
                        except TimeoutError:
                            # Wall-clock periodic DB revalidation even for silent or non-ping clients
                            last_check = asyncio.get_running_loop().time()
                            if not _is_ws_authorized():
                                return "revoked"
                            continue
                        now = asyncio.get_running_loop().time()
                        is_ping = isinstance(msg, dict) and msg.get("type") == "ping"
                        if is_ping or (now - last_check) >= recheck_interval:
                            last_check = now
                            if not _is_ws_authorized():
                                return "revoked"
                        if is_ping:
                            await ws.send_json({"type": "pong"})

                reader_task = asyncio.create_task(_ping_reader())
                get_task: asyncio.Task[dict[str, Any]] | None = None
                try:
                    while True:
                        get_task = asyncio.create_task(queue.get())
                        done, _ = await asyncio.wait(
                            [reader_task, get_task],
                            return_when=asyncio.FIRST_COMPLETED,
                        )
                        if reader_task in done:
                            get_task.cancel()
                            if reader_task.result() == "revoked":
                                await ws.send_json({"type": "account.revoked"})
                                await ws.close(code=4401, reason="session_revoked")
                            return
                        event = get_task.result()
                        get_task = None
                        ev_type = event.get("type")
                        if ev_type == "account.revoked":
                            await ws.send_json({"type": "account.revoked"})
                            await ws.close(code=4401, reason="session_revoked")
                            return
                        if ev_type == "session.revoked":
                            revoked_fam = event.get("family_id")
                            # Legacy tokens without fam claim fail closed on single-session revoke
                            if family_id is None or (revoked_fam and revoked_fam == family_id):
                                await ws.send_json({"type": "account.revoked", "family_id": revoked_fam})
                                await ws.close(code=4401, reason="session_revoked")
                                return
                            continue
                        # Verify account/session is still valid in SQLite before forwarding any event
                        if not _is_ws_authorized():
                            await ws.send_json({"type": "account.revoked"})
                            await ws.close(code=4401, reason="session_revoked")
                            return
                        await ws.send_json(event)
                finally:
                    if get_task is not None and not get_task.done():
                        get_task.cancel()
                    if not reader_task.done():
                        reader_task.cancel()
        except (WebSocketDisconnect, TimeoutError):
            return
        except Exception as exc:
            logger.debug("WS session closed ({})", type(exc).__name__)
            with contextlib.suppress(Exception):
                await ws.close(code=1011)

    return app
