"""Resolves exact authorized port inventory (including 0-battle ships) or public approximate fallback."""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from typing import Any

from loguru import logger

from wows_bot.clients.wg_api import PRIORITY_DISCORD, PRIORITY_POLLER, WGApiClient, WGApiError
from wows_bot.config import Realm
from wows_bot.db.repository import Repository, ShipMeta
from wows_bot.services.wg_auth import WgAuthService

ACCOUNT_STATS_CACHE_TTL_SECONDS = 300
ACCOUNT_STATS_CACHE_MAX_AGE_SECONDS = 6 * 3600

EXCLUDED_VORTEX_GROUPS = frozenset(
    {
        "clan",
        "event",
        "disabled",
        "preserved",
        "demoWithoutStats",
        "unavailable",
        "rental",
    }
)


@dataclass
class ResolvedPort:
    realm: Realm
    account_id: int
    nickname: str
    clan_tag: str | None
    mode: str  # "authorized" | "approximate"
    auth_status: str
    stale: bool
    fetched_at: int
    cache_ttl_s: int
    ship_ids: list[int]
    excluded: list[dict[str, Any]]
    sold_tech_tree_ids: list[int]
    currencies: dict[str, int] | None
    caveats: list[str] = field(default_factory=list)
    hidden_profile: bool = False
    refreshing: bool = False


class PortResolver:
    """Builds a clean port snapshot while enforcing strict caller-ownership for private data."""

    def __init__(self, repo: Repository, wg: WGApiClient, wg_auth: WgAuthService | None) -> None:
        self.repo = repo
        self.wg = wg
        self.wg_auth = wg_auth
        self._bg_refreshes: set[tuple[str, int]] = set()
        self._bg_tasks: set[asyncio.Task[None]] = set()

    async def cancel_background_tasks(self) -> None:
        tasks = [task for task in list(self._bg_tasks) if not task.done()]
        for task in tasks:
            task.cancel()
        self._bg_tasks.clear()
        self._bg_refreshes.clear()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    async def _get_cached_public(self, realm: Realm, account_id: int) -> dict[str, Any] | None:
        getter = getattr(self.repo, "get_account_stats_cache", None)
        if not callable(getter):
            return None
        cached = await asyncio.to_thread(getter, realm, account_id)
        return cached if isinstance(cached, dict) and "fetched_at" in cached else None

    async def _delete_cached_public(self, realm: Realm, account_id: int) -> None:
        deleter = getattr(self.repo, "delete_account_stats_cache", None)
        if callable(deleter):
            await asyncio.to_thread(deleter, realm, account_id)

    def _schedule_public_refresh(self, realm: Realm, account_id: int) -> None:
        key = (realm, int(account_id))
        if key in self._bg_refreshes:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        self._bg_refreshes.add(key)

        async def _runner() -> None:
            try:
                await self._fetch_and_cache_public(realm, account_id, priority=PRIORITY_POLLER)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.debug("Background festive public stats refresh failed {}:{}: {}", realm, account_id, exc)
            finally:
                self._bg_refreshes.discard(key)

        task = loop.create_task(_runner(), name=f"festive-pub-refresh-{realm}-{account_id}")
        self._bg_tasks.add(task)
        task.add_done_callback(self._bg_tasks.discard)

    async def _fetch_and_cache_public(
        self,
        realm: Realm,
        account_id: int,
        *,
        priority: int = PRIORITY_DISCORD,
    ) -> dict[str, Any] | None:
        fetch_started_at = int(time.time())
        acct_map = await self.wg.get_accounts_info_batch(
            realm,
            [account_id],
            priority=priority,
        )
        info = acct_map.get(account_id)
        if not isinstance(info, dict):
            return None
        if info.get("hidden_profile"):
            await self._delete_cached_public(realm, account_id)
            tracked_getter = getattr(self.repo, "get_tracked_account", None)
            tracked = tracked_getter(realm, account_id) if callable(tracked_getter) else None
            if tracked is not None and not tracked.hidden_profile:
                updater = getattr(self.repo, "update_tracked_account_poll_state", None)
                if callable(updater):
                    updater(
                        realm=realm,
                        account_id=account_id,
                        nickname=str(info.get("nickname") or tracked.nickname),
                        hidden_profile=True,
                    )
            clan: dict[str, Any] | None = None
            try:
                clan = await self.wg.get_account_clan(realm, account_id, priority=priority)
            except WGApiError:
                clan = None
            return {
                "account_info": info,
                "ships_stats": [],
                "clan": clan,
                "fetched_at": fetch_started_at,
            }

        rows, clan = await asyncio.gather(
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
                account_info=info,
                ships_stats=rows,
                clan=clan,
                fetched_at=fetch_started_at,
            )
        return {
            "account_info": info,
            "ships_stats": rows,
            "clan": clan,
            "fetched_at": now_ts,
        }

    def _compute_sold_tech_tree(self, clean_ids: list[int], played_ids: list[int]) -> list[int]:
        port_set = set(clean_ids)
        played_not_in_port = [sid for sid in played_ids if sid > 0 and sid not in port_set]
        if not played_not_in_port:
            return []
        meta_map = self.repo.get_ships_map(played_not_in_port)
        sold: list[int] = []
        for sid in played_not_in_port:
            sm = meta_map.get(sid)
            if sm and 5 <= sm.tier <= 10 and not sm.is_premium and not sm.is_special:
                sold.append(sid)
        return sorted(set(sold))

    async def resolve(
        self,
        *,
        realm: Realm,
        account_id: int,
        nickname: str,
        clan_tag: str | None = None,
        caller_owner_key: str | None = None,
        caller_fallback_owner_key: str | None = None,
        allow_private: bool = True,
        force_refresh: bool = False,
        include_wallet: bool = True,
    ) -> ResolvedPort:
        now = int(time.time())
        private_payload: dict[str, Any] | None = None
        meta: dict[str, Any] = {
            "mode": "approximate",
            "auth_status": "none",
            "stale": False,
            "fetched_at": now,
            "cache_ttl_s": ACCOUNT_STATS_CACHE_TTL_SECONDS,
        }

        if allow_private and self.wg_auth is not None and caller_owner_key:
            private_payload, meta = await self.wg_auth.get_private_port_payload(
                owner_key=caller_owner_key,
                fallback_owner_key=caller_fallback_owner_key,
                realm=realm,
                wg_account_id=account_id,
                force_refresh=force_refresh,
            )

        caveats: list[str] = []
        sold_tech_tree_ids: list[int] = []
        hidden_profile = False

        if private_payload is not None and meta.get("mode") == "authorized":
            raw_ids = [int(x) for x in (private_payload.get("port") or [])]
            resolved_nick = str(private_payload.get("nickname") or nickname)
            if meta.get("auth_status") == "expiring":
                caveats.append("token_expiring")
            if meta.get("stale"):
                caveats.append("snapshot_stale")

            clean_ids, excluded, enc_stale = self._filter_port_ships(raw_ids)
            if enc_stale:
                caveats.append("encyclopedia_stale")

            # Auto-detect previously played & sold tech-tree T5-T10 ships using persisted cache first
            # so authorized festive fetches are instantaneous without blocking on WG public APIs.
            cached_pub = await self._get_cached_public(realm, account_id)
            if cached_pub is not None and (cached_pub.get("account_info") or {}).get("hidden_profile"):
                await self._delete_cached_public(realm, account_id)
                cached_pub = None
            if not force_refresh and cached_pub is not None:
                played_ids = [
                    int(r["ship_id"])
                    for r in cached_pub["ships_stats"]
                    if int(r.get("ship_id") or 0) > 0
                    and int(((r.get("pvp") or {}).get("battles")) or 0) > 0
                ]
                sold_tech_tree_ids = self._compute_sold_tech_tree(clean_ids, played_ids)
                if not clan_tag and isinstance(cached_pub.get("clan"), dict) and cached_pub["clan"].get("tag"):
                    clan_tag = str(cached_pub["clan"]["tag"])
                if (now - int(cached_pub["fetched_at"])) >= ACCOUNT_STATS_CACHE_TTL_SECONDS:
                    self._schedule_public_refresh(realm, account_id)
            elif not force_refresh:
                snaps_getter = getattr(self.repo, "get_ship_snapshots", None)
                ship_snaps = snaps_getter(realm, account_id) if callable(snaps_getter) else {}
                if isinstance(ship_snaps, dict) and ship_snaps:
                    played_ids = [
                        int(sid)
                        for sid, data in ship_snaps.items()
                        if int(((data.get("pvp") or {}).get("battles")) or 0) > 0
                    ]
                    sold_tech_tree_ids = self._compute_sold_tech_tree(clean_ids, played_ids)
                    self._schedule_public_refresh(realm, account_id)
                else:
                    # No persisted public ship history yet: do not block authed port response on WG;
                    # warm the public cache in the background for subsequent loads.
                    self._schedule_public_refresh(realm, account_id)
            else:
                try:
                    fresh_pub = await self._fetch_and_cache_public(realm, account_id, priority=PRIORITY_DISCORD)
                    if fresh_pub is not None:
                        played_ids = [
                            int(r["ship_id"])
                            for r in fresh_pub["ships_stats"]
                            if int(r.get("ship_id") or 0) > 0
                            and int(((r.get("pvp") or {}).get("battles")) or 0) > 0
                        ]
                        sold_tech_tree_ids = self._compute_sold_tech_tree(clean_ids, played_ids)
                        if not clan_tag and isinstance(fresh_pub.get("clan"), dict) and fresh_pub["clan"].get("tag"):
                            clan_tag = str(fresh_pub["clan"]["tag"])
                except WGApiError:
                    if cached_pub is not None:
                        played_ids = [
                            int(r["ship_id"])
                            for r in cached_pub["ships_stats"]
                            if int(r.get("ship_id") or 0) > 0
                            and int(((r.get("pvp") or {}).get("battles")) or 0) > 0
                        ]
                        sold_tech_tree_ids = self._compute_sold_tech_tree(clean_ids, played_ids)

            currencies = (
                {
                    "gold": int(private_payload.get("gold") or 0),
                    "credits": int(private_payload.get("credits") or 0),
                    "free_xp": int(private_payload.get("free_xp") or 0),
                }
                if include_wallet
                else None
            )

            return ResolvedPort(
                realm=realm,
                account_id=account_id,
                nickname=resolved_nick,
                clan_tag=clan_tag,
                mode="authorized",
                auth_status=str(meta.get("auth_status") or "active"),
                stale=bool(meta.get("stale")),
                fetched_at=int(meta.get("fetched_at") or now),
                cache_ttl_s=int(meta.get("cache_ttl_s") or ACCOUNT_STATS_CACHE_TTL_SECONDS),
                ship_ids=clean_ids,
                excluded=excluded,
                sold_tech_tree_ids=sold_tech_tree_ids,
                currencies=currencies,
                caveats=caveats,
                hidden_profile=False,
                refreshing=bool(meta.get("refreshing")),
            )

        # Approximate public fallback (never returns currencies) — uses persistent 5-min SWR cache
        caveats.append("zero_battle_ships_missing")
        raw_pub_ids: list[int] = []
        fetched_at = now
        cached_pub = await self._get_cached_public(realm, account_id)
        if cached_pub is not None and (cached_pub.get("account_info") or {}).get("hidden_profile"):
            await self._delete_cached_public(realm, account_id)
            cached_pub = None

        tracked_getter = getattr(self.repo, "get_tracked_account", None)
        tracked = tracked_getter(realm, account_id) if callable(tracked_getter) else None
        pub_data: dict[str, Any] | None = None

        if not force_refresh and tracked is not None and tracked.hidden_profile:
            if cached_pub is not None:
                await self._delete_cached_public(realm, account_id)
            pub_data = {
                "account_info": {"nickname": tracked.nickname or nickname, "hidden_profile": True},
                "ships_stats": [],
                "clan": {"tag": tracked.clan_tag} if tracked.clan_tag else None,
                "fetched_at": now,
            }
        elif (
            not force_refresh
            and cached_pub is not None
            and (now - int(cached_pub["fetched_at"])) < ACCOUNT_STATS_CACHE_MAX_AGE_SECONDS
        ):
            pub_data = cached_pub
            if (now - int(cached_pub["fetched_at"])) >= ACCOUNT_STATS_CACHE_TTL_SECONDS:
                self._schedule_public_refresh(realm, account_id)
        else:
            try:
                pub_data = await self._fetch_and_cache_public(realm, account_id, priority=PRIORITY_DISCORD)
            except WGApiError:
                pub_data = cached_pub

        if pub_data is not None:
            fetched_at = int(pub_data.get("fetched_at") or now)
            info = pub_data.get("account_info") or {}
            if info.get("nickname"):
                nickname = str(info["nickname"])
            if not clan_tag and isinstance(pub_data.get("clan"), dict) and pub_data["clan"].get("tag"):
                clan_tag = str(pub_data["clan"]["tag"])
            if info.get("hidden_profile"):
                hidden_profile = True
                caveats.append("hidden_profile")
            else:
                raw_pub_ids = [
                    int(r["ship_id"])
                    for r in (pub_data.get("ships_stats") or [])
                    if int(r.get("ship_id") or 0) > 0
                ]

        clean_ids, excluded, enc_stale = self._filter_port_ships(raw_pub_ids)
        if enc_stale:
            caveats.append("encyclopedia_stale")

        return ResolvedPort(
            realm=realm,
            account_id=account_id,
            nickname=nickname,
            clan_tag=clan_tag,
            mode="approximate",
            auth_status=str(meta.get("auth_status") or "none"),
            stale=False,
            fetched_at=fetched_at,
            cache_ttl_s=ACCOUNT_STATS_CACHE_TTL_SECONDS,
            ship_ids=clean_ids,
            excluded=excluded,
            sold_tech_tree_ids=[],
            currencies=None,
            caveats=caveats,
            hidden_profile=hidden_profile,
        )

    def _filter_port_ships(self, raw_ids: list[int]) -> tuple[list[int], list[dict[str, Any]], bool]:
        unique_ids = list(dict.fromkeys(int(x) for x in raw_ids if int(x) > 0))
        if not unique_ids:
            return [], [], False

        ships_map: dict[int, ShipMeta] = self.repo.get_ships_map(unique_ids)
        tags_map = self.repo.get_ship_tags_map(unique_ids)

        kept: list[int] = []
        excluded: list[dict[str, Any]] = []
        has_unknown = False

        for sid in unique_ids:
            sm = ships_map.get(sid)
            tg = tags_map.get(sid) or {}
            vgroup = str(tg.get("vortex_group") or "")
            raw_name = str(tg.get("raw_name") or (sm.name_en if sm else ""))
            tags = tg.get("tags") or []

            if raw_name.startswith("["):
                excluded.append({"ship_id": sid, "reason": "rental"})
                continue
            if vgroup in EXCLUDED_VORTEX_GROUPS:
                excluded.append({"ship_id": sid, "reason": vgroup})
                continue
            if any(t in ("demoWithoutStats", "clanShip") for t in tags):
                excluded.append({"ship_id": sid, "reason": "test"})
                continue
            if sm is None:
                has_unknown = True
                # Keep unknown IDs out of Snowflake tier counts until encyclopedia refreshes
                excluded.append({"ship_id": sid, "reason": "unknown"})
                continue
            kept.append(sid)

        return kept, excluded, has_unknown
