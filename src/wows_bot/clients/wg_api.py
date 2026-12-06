"""Official Wargaming Developer API, Vortex Encyclopedia & Clan Portal client (NA / EU / ASIA)."""

from __future__ import annotations

import asyncio
import heapq
import time
from collections import deque
from typing import Any
from urllib.parse import unquote, urlparse

import httpx
from loguru import logger

from wows_bot.config import (
    ALLOWED_WG_ICON_SUFFIXES,
    WG_API_BASES,
    WG_AUTH_BASES,
    WG_CLAN_PORTAL_BASES,
    WG_GLOSS_ICON_BASE,
    WG_OPENID_HOSTS,
    WG_VORTEX_BASES,
    Realm,
)
from wows_bot.db.repository import ShipMeta

SHIP_EXTRA_FIELDS = "pvp_solo,pvp_div2,pvp_div3,rank_solo"
RADAR_SHIP_FIELDS = (
    "ship_id,pvp.battles,pvp.wins,pvp.damage_dealt,pvp.frags,pvp.xp,pvp.survived_battles,"
    "pvp.damage_scouting,pvp.art_agro,pvp.torpedo_agro,pvp.planes_killed,"
    "pvp.capture_points,pvp.dropped_capture_points"
)

PRIORITY_DISCORD = 0
PRIORITY_RADAR = 1
PRIORITY_POSTGAME = 2
PRIORITY_POLLER = 3

_SHIP_TYPE_TAGS = ("Battleship", "Cruiser", "Destroyer", "AirCarrier", "Submarine")


class WGApiError(RuntimeError):
    """Sanitized exception raised on WG API errors (never includes application_id or access_token)."""

    def __init__(
        self,
        message: str,
        *,
        code: int | None = None,
        wg_message: str = "",
    ) -> None:
        super().__init__(message)
        self.code = code
        self.wg_message = wg_message


def sanitize_wg_icon_url(raw_url: str | None) -> str:
    """Allow only HTTPS URLs hosted on official Wargaming CDN domains."""
    if not raw_url or not isinstance(raw_url, str):
        return ""
    parsed = urlparse(raw_url.strip())
    if parsed.scheme != "https" or not parsed.hostname:
        return ""
    host = parsed.hostname.lower()
    if any(host.endswith(suffix) for suffix in ALLOWED_WG_ICON_SUFFIXES):
        return raw_url.strip()
    return ""


def _vortex_icon_url(rel: str | None) -> str:
    if not rel or not isinstance(rel, str):
        return ""
    clean = rel.strip().lstrip("/")
    if not clean or clean.startswith("gui/"):
        return ""
    if clean.startswith("https://"):
        return sanitize_wg_icon_url(clean)
    return sanitize_wg_icon_url(f"{WG_GLOSS_ICON_BASE}{clean}")


class _PriorityAsyncRateLimiter:
    """Priority-lane async token-bucket rate limiter with anti-starvation poller reservation.

    Lanes: 0 (Discord commands) > 1 (Live radar) > 2 (Post-game) > 3 (Background poller).
    Every 5th slot (or when a poller request has waited >= 2s), a waiting low-priority
    request is promoted so interactive traffic cannot starve background polling.
    """

    def __init__(self, rate_per_sec: float = 8.0) -> None:
        self._interval = 1.0 / max(1.0, rate_per_sec)
        self._next_allowed = 0.0
        self._seq = 0
        self._high_streak = 0
        self._closed = False
        self._heap: list[tuple[int, int, float, asyncio.Future[None]]] = []
        self._poller_queue: deque[tuple[int, float, asyncio.Future[None]]] = deque()
        self._dispatch_task: asyncio.Task[None] | None = None
        self._wakeup = asyncio.Event()

    def _ensure_dispatcher(self) -> None:
        if self._dispatch_task is None or self._dispatch_task.done():
            self._dispatch_task = asyncio.create_task(self._dispatch_loop())

    async def acquire(self, priority: int = PRIORITY_DISCORD) -> None:
        if self._closed:
            raise WGApiError("WG API client is closed")
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[None] = loop.create_future()
        self._seq += 1
        now = time.monotonic()
        if priority >= PRIORITY_POLLER:
            self._poller_queue.append((self._seq, now, fut))
        else:
            heapq.heappush(self._heap, (priority, self._seq, now, fut))
        self._ensure_dispatcher()
        self._wakeup.set()
        try:
            await fut
        except asyncio.CancelledError:
            if not fut.done():
                fut.cancel()
            raise

    def _pop_next_waiter(self, now: float) -> asyncio.Future[None] | None:
        while self._heap and self._heap[0][3].cancelled():
            heapq.heappop(self._heap)
        while self._poller_queue and self._poller_queue[0][2].cancelled():
            self._poller_queue.popleft()

        has_high = bool(self._heap)
        has_poller = bool(self._poller_queue)
        if not has_high and not has_poller:
            return None

        promote_poller = False
        if has_poller and has_high:
            oldest_poller_ts = self._poller_queue[0][1]
            if self._high_streak >= 4 or (now - oldest_poller_ts) >= 2.0:
                promote_poller = True

        if promote_poller or not has_high:
            self._high_streak = 0
            _, _, fut = self._poller_queue.popleft()
            return fut

        self._high_streak += 1
        _, _, _, fut = heapq.heappop(self._heap)
        return fut

    async def _dispatch_loop(self) -> None:
        while not self._closed:
            if not self._heap and not self._poller_queue:
                self._wakeup.clear()
                if not self._heap and not self._poller_queue:
                    try:
                        await asyncio.wait_for(self._wakeup.wait(), timeout=30.0)
                    except TimeoutError:
                        if not self._heap and not self._poller_queue:
                            return
                continue

            now = time.monotonic()
            if now < self._next_allowed:
                await asyncio.sleep(self._next_allowed - now)
                now = time.monotonic()

            fut = self._pop_next_waiter(now)
            if fut is None or fut.cancelled():
                continue
            self._next_allowed = now + self._interval
            if not fut.done():
                fut.set_result(None)

    def close(self) -> None:
        self._closed = True
        if self._dispatch_task is not None and not self._dispatch_task.done():
            self._dispatch_task.cancel()
        self._dispatch_task = None
        while self._heap:
            _, _, _, fut = heapq.heappop(self._heap)
            if not fut.done():
                fut.set_exception(WGApiError("WG API client closed"))
        while self._poller_queue:
            _, _, fut = self._poller_queue.popleft()
            if not fut.done():
                fut.set_exception(WGApiError("WG API client closed"))


class _ProjectionCache:
    """In-memory TTL cache keyed by (realm, account_id, projection) with max-size eviction."""

    def __init__(self, ttl_seconds: float = 900.0, max_entries: int = 2000) -> None:
        self._ttl = ttl_seconds
        self._max_entries = max_entries
        self._store: dict[tuple[str, int, str], tuple[float, Any]] = {}

    def get(self, realm: str, account_id: int, projection: str) -> Any | None:
        key = (realm, account_id, projection)
        item = self._store.get(key)
        if item is None:
            return None
        expires_at, val = item
        if time.monotonic() > expires_at:
            self._store.pop(key, None)
            return None
        return val

    def set(self, realm: str, account_id: int, projection: str, value: Any) -> None:
        now = time.monotonic()
        if len(self._store) >= self._max_entries:
            expired = [k for k, (exp, _) in self._store.items() if exp <= now]
            for k in expired:
                self._store.pop(k, None)
            if len(self._store) >= self._max_entries:
                oldest = sorted(self._store.items(), key=lambda kv: kv[1][0])[: self._max_entries // 4]
                for k, _ in oldest:
                    self._store.pop(k, None)
        self._store[(realm, account_id, projection)] = (now + self._ttl, value)


class WGApiClient:
    def __init__(self, application_id: str, timeout: float = 15.0, rate_per_sec: float = 8.0) -> None:
        self.application_id = application_id.strip()
        self._client = httpx.AsyncClient(timeout=timeout, http2=False, follow_redirects=False)
        self._limiter = _PriorityAsyncRateLimiter(rate_per_sec=rate_per_sec)
        self._cache = _ProjectionCache(ttl_seconds=900.0, max_entries=2000)

    async def aclose(self) -> None:
        self._limiter.close()
        await self._client.aclose()

    def _ensure_key(self) -> None:
        if not self.application_id:
            raise WGApiError("WG_APPLICATION_ID is not configured")

    async def _request_raw(
        self,
        realm: Realm,
        path: str,
        params: dict[str, Any] | None = None,
        *,
        max_retries: int = 3,
        api_max_retries: int = 4,
        priority: int = PRIORITY_DISCORD,
    ) -> dict[str, Any]:
        """Issue a priority-rate-limited WG API GET with retries; never leaks application_id."""
        self._ensure_key()
        query = {"application_id": self.application_id}
        if params:
            query.update({k: v for k, v in params.items() if v is not None})
        url = f"{WG_API_BASES[realm]}{path}"

        last_err: WGApiError | None = None
        total_attempts = max(max_retries, api_max_retries)
        for attempt in range(total_attempts):
            await self._limiter.acquire(priority=priority)
            try:
                resp = await self._client.get(url, params=query)
            except httpx.TimeoutException as exc:
                last_err = WGApiError(f"WG API timeout on {realm}:{path}")
                if attempt + 1 < max_retries:
                    await asyncio.sleep(0.5 * (2**attempt))
                    continue
                raise last_err from exc
            except httpx.HTTPError:
                # Never include exc's raw message (may contain request URL with application_id)
                raise WGApiError(f"WG API network error on {realm}:{path}") from None

            if resp.status_code in (429, 500, 502, 503, 504):
                last_err = WGApiError(f"WG API HTTP {resp.status_code} on {realm}:{path}")
                if attempt + 1 < max_retries:
                    await asyncio.sleep(0.75 * (2**attempt))
                    continue
                raise last_err

            if resp.status_code >= 400:
                raise WGApiError(f"WG API HTTP {resp.status_code} on {realm}:{path}")

            try:
                payload = resp.json()
            except ValueError as exc:
                raise WGApiError(f"WG API invalid JSON on {realm}:{path}") from exc

            if payload.get("status") != "ok":
                err = payload.get("error") or {}
                code = err.get("code")
                msg = str(err.get("message") or "unknown")
                last_err = WGApiError(
                    f"WG API error ({code}) on {realm}:{path}: {msg}",
                    code=int(code) if isinstance(code, int) else None,
                    wg_message=msg,
                )
                # 407 REQUEST_LIMIT_EXCEEDED = rate limit (never retry 407 INVALID_ACCESS_TOKEN);
                # 504 SOURCE_NOT_AVAILABLE = WG backend briefly unreachable.
                is_retryable_wg_err = (
                    (code == 407 and msg == "REQUEST_LIMIT_EXCEEDED")
                    or code == 504
                )
                if is_retryable_wg_err and attempt + 1 < api_max_retries:
                    await asyncio.sleep(1.0 * (2**attempt))
                    continue
                raise last_err

            return payload

        raise last_err or WGApiError(f"WG API failed on {realm}:{path}")

    async def _post_raw(
        self,
        realm: Realm,
        url: str,
        label: str,
        form_data: dict[str, Any],
        *,
        max_retries: int = 3,
        priority: int = PRIORITY_DISCORD,
    ) -> dict[str, Any]:
        """Issue a priority-rate-limited WG API POST with form body (keeps access_token out of URLs)."""
        self._ensure_key()
        body = {"application_id": self.application_id}
        body.update({k: v for k, v in form_data.items() if v is not None})

        last_err: WGApiError | None = None
        for attempt in range(max_retries):
            await self._limiter.acquire(priority=priority)
            try:
                resp = await self._client.post(url, data=body)
            except httpx.TimeoutException as exc:
                last_err = WGApiError(f"WG API timeout on {realm}:{label}")
                if attempt + 1 < max_retries:
                    await asyncio.sleep(0.5 * (2**attempt))
                    continue
                raise last_err from exc
            except httpx.HTTPError:
                raise WGApiError(f"WG API network error on {realm}:{label}") from None

            if resp.status_code in (429, 500, 502, 503, 504):
                last_err = WGApiError(
                    f"WG API HTTP {resp.status_code} on {realm}:{label}",
                    code=resp.status_code,
                    wg_message=f"HTTP_{resp.status_code}",
                )
                if attempt + 1 < max_retries:
                    await asyncio.sleep(0.75 * (2**attempt))
                    continue
                raise last_err

            if resp.status_code >= 400:
                raise WGApiError(
                    f"WG API HTTP {resp.status_code} on {realm}:{label}",
                    code=resp.status_code,
                    wg_message=f"HTTP_{resp.status_code}",
                )

            try:
                payload = resp.json()
            except ValueError as exc:
                raise WGApiError(f"WG API invalid JSON on {realm}:{label}") from exc

            if not isinstance(payload, dict):
                raise WGApiError(f"WG API invalid JSON envelope on {realm}:{label}")

            if payload.get("status") != "ok":
                raw_err = payload.get("error")
                err = raw_err if isinstance(raw_err, dict) else {}
                code = err.get("code")
                msg = str(err.get("message") or "unknown")
                last_err = WGApiError(
                    f"WG API error ({code}) on {realm}:{label}: {msg}",
                    code=int(code) if isinstance(code, int) else None,
                    wg_message=msg,
                )
                is_retryable = (
                    (code == 407 and msg == "REQUEST_LIMIT_EXCEEDED")
                    or code == 504
                )
                if is_retryable and attempt + 1 < max_retries:
                    await asyncio.sleep(1.0 * (2**attempt))
                    continue
                raise last_err

            return payload

        raise last_err or WGApiError(f"WG API failed on {realm}:{label}")

    async def auth_login_url(
        self,
        realm: Realm,
        redirect_uri: str,
        expires_at: int,
        *,
        priority: int = PRIORITY_POSTGAME,
    ) -> str:
        """Resolve a Wargaming OpenID login URL server-side via POST /wot/auth/login/ (nofollow=1).

        Calling from the server preserves WG Developer Room IP restrictions and keeps
        WG_APPLICATION_ID out of end-user browser URLs.
        """
        url = f"{WG_AUTH_BASES[realm]}/login/"
        payload = await self._post_raw(
            realm,
            url,
            "/wot/auth/login/",
            {
                "redirect_uri": redirect_uri,
                "expires_at": str(int(expires_at)),
                "display": "page",
                "nofollow": "1",
            },
            max_retries=1,
            priority=priority,
        )
        data = payload.get("data")
        raw_loc = data.get("location") if isinstance(data, dict) else None
        if not isinstance(raw_loc, str):
            raise WGApiError(f"WG API invalid auth/login response on {realm}")
        location = raw_loc.strip()
        if not location:
            raise WGApiError(f"WG API invalid auth/login response on {realm}")
        if any(ord(ch) <= 0x20 or ord(ch) == 0x7F for ch in location) or "\\" in location:
            raise WGApiError(f"WG API returned invalid OpenID location on {realm}")
        try:
            parsed = urlparse(location)
            _ = parsed.port
        except ValueError as exc:
            raise WGApiError(f"WG API invalid OpenID location on {realm}") from exc
        allowed_hosts = (WG_OPENID_HOSTS[realm], "wargaming.net")
        unquoted_path = unquote(parsed.path)
        path_segments = unquoted_path.split("/")
        allowed_prefixes = ("/id/openid/", "/id/login/", "/id/signin/")
        if (
            parsed.scheme != "https"
            or parsed.netloc.lower() not in allowed_hosts
            or parsed.fragment
            or "\\" in unquoted_path
            or "." in path_segments
            or ".." in path_segments
            or not unquoted_path.startswith(allowed_prefixes)
        ):
            raise WGApiError(f"WG API returned unexpected OpenID location on {realm}")
        # Note: Wargaming's OpenID provider legitimately embeds application_id inside its
        # openid.return_to query param for the consent screen; IP restrictions on the WG app
        # still protect server-to-server API endpoints.
        return location

    async def auth_prolongate(
        self,
        realm: Realm,
        access_token: str,
        expires_at: int,
        *,
        priority: int = PRIORITY_POLLER,
    ) -> dict[str, Any]:
        """Extend/rotate an active WG OpenID access_token via POST form body."""
        url = f"{WG_AUTH_BASES[realm]}/prolongate/"
        payload = await self._post_raw(
            realm,
            url,
            "/wot/auth/prolongate/",
            {"access_token": access_token, "expires_at": str(int(expires_at))},
            priority=priority,
            max_retries=1,
        )
        data = payload.get("data")
        if not isinstance(data, dict) or not data.get("access_token"):
            raise WGApiError(f"WG API invalid prolongate response on {realm}")
        return data

    async def auth_logout(
        self,
        realm: Realm,
        access_token: str,
        *,
        priority: int = PRIORITY_DISCORD,
    ) -> None:
        """Revoke a WG OpenID access_token via POST form body."""
        url = f"{WG_AUTH_BASES[realm]}/logout/"
        await self._post_raw(
            realm,
            url,
            "/wot/auth/logout/",
            {"access_token": access_token},
            max_retries=2,
            priority=priority,
        )

    async def get_account_private(
        self,
        realm: Realm,
        account_id: int,
        access_token: str,
        *,
        priority: int = PRIORITY_DISCORD,
    ) -> dict[str, Any] | None:
        """Fetch authenticated private port ship IDs and wallet balances via POST form body."""
        url = f"{WG_API_BASES[realm]}/account/info/"
        payload = await self._post_raw(
            realm,
            url,
            "/account/info/[private]",
            {
                "account_id": str(int(account_id)),
                "access_token": access_token,
                "extra": "private.port",
                "fields": "nickname,hidden_profile,private.port,private.gold,private.credits,private.free_xp",
            },
            priority=priority,
        )
        data = payload.get("data")
        if not isinstance(data, dict):
            return None
        return data.get(str(int(account_id)))

    async def _get(
        self,
        realm: Realm,
        path: str,
        params: dict[str, Any] | None = None,
        *,
        priority: int = PRIORITY_DISCORD,
    ) -> Any:
        payload = await self._request_raw(realm, path, params, priority=priority)
        return payload.get("data")

    async def search_account(
        self,
        realm: Realm,
        nickname: str,
        limit: int = 5,
        *,
        priority: int = PRIORITY_DISCORD,
    ) -> list[dict[str, Any]]:
        data = await self._get(realm, "/account/list/", {"search": nickname, "limit": limit}, priority=priority)
        return data or []

    async def search_accounts_exact_batch(
        self,
        realm: Realm,
        nicknames: list[str],
        *,
        priority: int = PRIORITY_RADAR,
    ) -> dict[str, dict[str, Any]]:
        """Resolve up to 100 comma-separated nicknames per WG API call with type=exact.

        Never performs fuzzy fallback; keys in returned dict are lowercased nicknames.
        """
        cleaned: list[str] = []
        seen: set[str] = set()
        for raw in nicknames:
            name = raw.strip()
            if not name or "," in name:
                continue
            low = name.lower()
            if low not in seen:
                seen.add(low)
                cleaned.append(name)

        _SEARCH_VALIDATION_MESSAGES = frozenset(
            {
                "INVALID_SEARCH",
                "NOT_ENOUGH_SEARCH_LENGTH",
                "SEARCH_NOT_SPECIFIED",
                "SEARCH_LIST_LIMIT_EXCEEDED",
            }
        )
        result: dict[str, dict[str, Any]] = {}

        async def _resolve_chunk(chunk: list[str]) -> None:
            if not chunk:
                return
            try:
                data = await self._get(
                    realm,
                    "/account/list/",
                    {"search": ",".join(chunk), "type": "exact"},
                    priority=priority,
                )
            except WGApiError as exc:
                # Only bisect on confirmed search-input validation errors so one malformed/short
                # nickname doesn't poison the lobby; never bisect/swallow auth, IP, or 504 errors.
                is_validation_err = (
                    exc.code in (402, 407)
                    and exc.wg_message in _SEARCH_VALIDATION_MESSAGES
                )
                if not is_validation_err:
                    raise
                if len(chunk) == 1:
                    return
                mid = len(chunk) // 2
                await _resolve_chunk(chunk[:mid])
                await _resolve_chunk(chunk[mid:])
                return

            if isinstance(data, list):
                for entry in data:
                    nick = str(entry.get("nickname") or "")
                    if nick:
                        result[nick.lower()] = entry

        for i in range(0, len(cleaned), 100):
            await _resolve_chunk(cleaned[i : i + 100])
        return result

    async def get_accounts_info_batch(
        self,
        realm: Realm,
        account_ids: list[int],
        *,
        fields: str | None = None,
        priority: int = PRIORITY_DISCORD,
    ) -> dict[int, dict[str, Any]]:
        """Fetch up to 100 accounts per HTTP call (chunks automatically)."""
        result: dict[int, dict[str, Any]] = {}
        for i in range(0, len(account_ids), 100):
            chunk = account_ids[i : i + 100]
            data = await self._get(
                realm,
                "/account/info/",
                {
                    "account_id": ",".join(str(aid) for aid in chunk),
                    "fields": fields,
                },
                priority=priority,
            )
            if isinstance(data, dict):
                for aid_str, info in data.items():
                    if info is not None:
                        result[int(aid_str)] = info
        return result

    async def get_account_ships_stats(
        self,
        realm: Realm,
        account_id: int,
        *,
        ship_id: int | None = None,
        extra: str | None = SHIP_EXTRA_FIELDS,
        fields: str | None = None,
        priority: int = PRIORITY_DISCORD,
        use_cache: bool = False,
        bypass_cache: bool = False,
    ) -> list[dict[str, Any]]:
        projection = f"ships:{ship_id or 'all'}:{extra or ''}:{fields or ''}"
        if use_cache and not bypass_cache:
            cached = self._cache.get(realm, account_id, projection)
            if cached is not None:
                return cached

        data = await self._get(
            realm,
            "/ships/stats/",
            {
                "account_id": account_id,
                "ship_id": ship_id,
                "extra": extra,
                "fields": fields,
            },
            priority=priority,
        )
        rows = (data.get(str(account_id)) or []) if isinstance(data, dict) else []
        if use_cache:
            self._cache.set(realm, account_id, projection, rows)
        return rows

    async def get_account_clan(
        self,
        realm: Realm,
        account_id: int,
        *,
        priority: int = PRIORITY_DISCORD,
    ) -> dict[str, Any] | None:
        batch = await self.get_accounts_clan_batch(realm, [account_id], priority=priority)
        return batch.get(account_id)

    async def get_accounts_clan_batch(
        self,
        realm: Realm,
        account_ids: list[int],
        *,
        priority: int = PRIORITY_RADAR,
    ) -> dict[int, dict[str, Any] | None]:
        """Batch-fetch clan memberships for up to 100 account IDs per WG call."""
        result: dict[int, dict[str, Any] | None] = {}
        unique_ids = list(dict.fromkeys(account_ids))
        for i in range(0, len(unique_ids), 100):
            chunk = unique_ids[i : i + 100]
            data = await self._get(
                realm,
                "/clans/accountinfo/",
                {"account_id": ",".join(str(aid) for aid in chunk), "extra": "clan"},
                priority=priority,
            )
            if isinstance(data, dict):
                for aid_str, entry in data.items():
                    result[int(aid_str)] = entry.get("clan") if isinstance(entry, dict) else None
        return result

    async def search_clan(
        self,
        realm: Realm,
        tag: str,
        limit: int = 5,
        *,
        priority: int = PRIORITY_DISCORD,
    ) -> list[dict[str, Any]]:
        data = await self._get(realm, "/clans/list/", {"search": tag, "limit": limit}, priority=priority)
        return data or []

    async def get_clan_info(
        self,
        realm: Realm,
        clan_id: int,
        *,
        priority: int = PRIORITY_DISCORD,
    ) -> dict[str, Any] | None:
        data = await self._get(
            realm,
            "/clans/info/",
            {"clan_id": clan_id, "extra": "members"},
            priority=priority,
        )
        if not isinstance(data, dict):
            return None
        return data.get(str(clan_id))

    async def get_clan_wars_ladder(
        self,
        realm: Realm,
        *,
        season: int | None = None,
        league: int = 0,
        division: int = 1,
    ) -> list[dict[str, Any]]:
        """Query WG's official Clan Portal ladder API (no API key needed)."""
        url = f"{WG_CLAN_PORTAL_BASES[realm]}/ladder/structure/"
        params: dict[str, Any] = {"realm": realm, "league": league, "division": division}
        if season is not None:
            params["season"] = season
        try:
            resp = await self._client.get(url, params=params)
            if resp.status_code >= 400:
                raise WGApiError(f"WG Clan Portal HTTP {resp.status_code}")
            data = resp.json()
            return data if isinstance(data, list) else []
        except httpx.HTTPError:
            raise WGApiError("WG Clan Portal network error") from None

    async def fetch_vortex_account_ships_pvp(
        self, realm: Realm, account_id: int
    ) -> list[dict[str, float | int]]:
        """Fetch per-ship career PvP stats including Premium-free `original_exp` from WG Vortex.

        Used strictly for background single-ship population baselines (never blocks live radar).
        """
        base = WG_VORTEX_BASES.get(realm)
        if not base or account_id <= 0:
            return []
        url = f"{base}/accounts/{int(account_id)}/ships/pvp/"
        try:
            resp = await self._client.get(
                url,
                headers={"User-Agent": "wows-stats-police/1.0"},
                timeout=10.0,
            )
            if resp.status_code >= 400:
                logger.debug("WG Vortex ships/pvp HTTP {} for {}:{}", resp.status_code, realm, account_id)
                return []
            payload = resp.json()
            data = payload.get("data") if isinstance(payload, dict) else None
            acct = data.get(str(account_id)) if isinstance(data, dict) else None
            if not isinstance(acct, dict) or acct.get("hidden_profile"):
                return []
            stats = acct.get("statistics")
            if not isinstance(stats, dict):
                return []
            samples: list[dict[str, float | int]] = []
            for sid_str, entry in stats.items():
                if not str(sid_str).isdigit() or not isinstance(entry, dict):
                    continue
                pvp = entry.get("pvp")
                if not isinstance(pvp, dict):
                    continue
                battles = int(pvp.get("battles_count") or 0)
                if battles < 10:
                    continue
                orig_exp = float(pvp.get("original_exp") or 0.0)
                wins = max(0, min(battles, int(pvp.get("wins") or 0)))
                sample: dict[str, float | int] = {
                    "ship_id": int(sid_str),
                    "battles": battles,
                    "avg_spotting": max(0.0, float(pvp.get("scouting_damage") or 0.0)) / battles,
                    "avg_potential": (
                        max(0.0, float(pvp.get("art_agro") or 0.0))
                        + max(0.0, float(pvp.get("tpd_agro") or 0.0))
                    ) / battles,
                    "avg_planes": max(0.0, float(pvp.get("planes_killed") or 0.0)) / battles,
                    "avg_survival": max(0.0, min(float(battles), float(pvp.get("survived") or 0.0))) / battles,
                }
                if orig_exp > 0:
                    avg_base_xp = orig_exp / battles
                    avg_raw_xp = orig_exp / (battles + 0.5 * wins)
                    if 100.0 <= avg_raw_xp <= 4000.0 and 100.0 <= avg_base_xp <= 5000.0:
                        sample["avg_raw_xp"] = avg_raw_xp
                        sample["avg_base_xp"] = avg_base_xp
                samples.append(sample)
            return samples
        except Exception as exc:
            logger.debug("WG Vortex ships/pvp failed for {}:{} ({})", realm, account_id, type(exc).__name__)
            return []

    async def fetch_vortex_vehicles(self, realm: Realm = "na") -> dict[int, dict[str, Any]]:
        """Fetch official WG Vortex vehicle encyclopedia containing uncensored zh_sg names."""
        url = f"{WG_VORTEX_BASES[realm]}/encyclopedia/en/vehicles/"
        try:
            resp = await self._client.get(url, headers={"User-Agent": "wows-stats-police/1.0"})
            if resp.status_code >= 400:
                logger.warning("WG Vortex encyclopedia HTTP {} on {}", resp.status_code, realm)
                return {}
            payload = resp.json()
            raw = payload.get("data") if isinstance(payload, dict) else None
            if not isinstance(raw, dict):
                return {}
            return {int(sid): info for sid, info in raw.items() if str(sid).isdigit() and isinstance(info, dict)}
        except Exception as exc:
            logger.warning("WG Vortex encyclopedia fetch failed ({}): {}", type(exc).__name__, exc)
            return {}

    async def fetch_encyclopedia_ships(self, realm: Realm = "na") -> list[ShipMeta]:
        """Fetch WG ship encyclopedia using uncensored Simplified Chinese (zh_sg) from WG Vortex.

        Overlays WG Vortex `localization.shortmark.zh_sg` (e.g. 萨摩, 大和, 岛风) over WG
        Developer API entries (which only offer censored `zh-cn` names like 鹏, 鲸, 芒), and
        backfills newer ships present in Vortex that are missing from `/encyclopedia/ships/`.
        """
        vortex_map = await self.fetch_vortex_vehicles(realm)
        en_map: dict[int, dict[str, Any]] = {}
        zh_cn_map: dict[int, dict[str, Any]] = {}

        if self.application_id:
            try:
                en_map = await self._fetch_encyclopedia_lang(realm, "en")
            except Exception as exc:
                logger.warning("WG /encyclopedia/ships en fetch failed ({}): {}", type(exc).__name__, exc)
            try:
                zh_cn_map = await self._fetch_encyclopedia_lang(realm, "zh-cn")
            except Exception as exc:
                logger.warning("WG /encyclopedia/ships zh-cn fetch failed ({}): {}", type(exc).__name__, exc)

        self.last_encyclopedia_had_vortex = bool(vortex_map)
        self.last_encyclopedia_ship_tags: dict[int, dict[str, Any]] = {}

        all_ids = set(en_map.keys()) | set(vortex_map.keys())
        ships: list[ShipMeta] = []
        for sid in all_ids:
            en = en_map.get(sid) or {}
            zh_cn = zh_cn_map.get(sid) or {}
            vortex = vortex_map.get(sid) or {}

            v_loc = vortex.get("localization") or {}
            v_short = v_loc.get("shortmark") or {}
            v_mark = v_loc.get("mark") or {}

            name_en = str(
                en.get("name")
                or v_short.get("en")
                or v_mark.get("en")
                or f"Ship-{sid}"
            )
            # Prefer uncensored Simplified Chinese (zh_sg) from WG Vortex -> zh_cn -> en
            name_zh = str(
                v_short.get("zh_sg")
                or v_mark.get("zh_sg")
                or zh_cn.get("name")
                or v_short.get("zh_cn")
                or name_en
            )

            tags = vortex.get("tags") or []
            vortex_group = str(vortex.get("group") or "")
            raw_vortex_name = str(v_short.get("en") or v_mark.get("en") or en.get("name") or "")
            if vortex or raw_vortex_name.startswith("["):
                self.last_encyclopedia_ship_tags[sid] = {
                    "vortex_group": vortex_group,
                    "tags": [str(t) for t in tags] if isinstance(tags, list) else [],
                    "raw_name": raw_vortex_name,
                }
            v_type = next((t for t in _SHIP_TYPE_TAGS if t in tags), "")
            tier = int(en.get("tier") or vortex.get("level") or 0)
            ship_type = str(en.get("type") or v_type or "")
            nation = str(en.get("nation") or vortex.get("nation") or "")
            is_premium = bool(en.get("is_premium") or ("premium" in tags))
            is_special = bool(en.get("is_special") or ("special" in tags) or ("superShip" in tags))

            images = en.get("images") or {}
            v_icons = vortex.get("icons") or {}
            icon_small = sanitize_wg_icon_url(images.get("small")) or _vortex_icon_url(v_icons.get("small"))
            icon_medium = sanitize_wg_icon_url(images.get("medium")) or _vortex_icon_url(v_icons.get("medium"))
            icon_large = sanitize_wg_icon_url(images.get("large")) or _vortex_icon_url(v_icons.get("large"))

            ships.append(
                ShipMeta(
                    ship_id=sid,
                    name_en=name_en,
                    name_zh=name_zh,
                    tier=tier,
                    ship_type=ship_type,
                    nation=nation,
                    is_premium=is_premium,
                    is_special=is_special,
                    icon_small=icon_small,
                    icon_medium=icon_medium,
                    icon_large=icon_large,
                )
            )
        logger.info(
            "Fetched {} ships (WG encyclopedia={} + Vortex zh_sg={})",
            len(ships),
            len(en_map),
            len(vortex_map),
        )
        return ships

    async def _fetch_encyclopedia_lang(self, realm: Realm, language: str) -> dict[int, dict[str, Any]]:
        out: dict[int, dict[str, Any]] = {}
        page = 1
        while True:
            payload = await self._request_raw(
                realm,
                "/encyclopedia/ships/",
                {
                    "language": language,
                    "limit": 100,
                    "page_no": page,
                    "fields": "ship_id,name,tier,type,nation,is_premium,is_special,images",
                },
                priority=PRIORITY_POLLER,
            )
            data = payload.get("data") or {}
            for sid_str, info in data.items():
                if info:
                    out[int(sid_str)] = info
            meta = payload.get("meta") or {}
            page_total = int(meta.get("page_total") or 1)
            if page >= page_total:
                break
            page += 1
        return out
