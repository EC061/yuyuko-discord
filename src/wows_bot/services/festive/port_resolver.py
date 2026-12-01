"""Resolves exact authorized port inventory (including 0-battle ships) or public approximate fallback."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

from wows_bot.clients.wg_api import PRIORITY_DISCORD, WGApiClient, WGApiError
from wows_bot.config import Realm
from wows_bot.db.repository import Repository, ShipMeta
from wows_bot.services.wg_auth import WgAuthService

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


class PortResolver:
    """Builds a clean port snapshot while enforcing strict caller-ownership for private data."""

    def __init__(self, repo: Repository, wg: WGApiClient, wg_auth: WgAuthService | None) -> None:
        self.repo = repo
        self.wg = wg
        self.wg_auth = wg_auth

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
        private_payload: dict[str, Any] | None = None
        meta: dict[str, Any] = {
            "mode": "approximate",
            "auth_status": "none",
            "stale": False,
            "fetched_at": int(time.time()),
            "cache_ttl_s": 900,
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

            # Auto-detect previously played & sold tech-tree T5-T10 ships via public ships/stats - private.port
            try:
                pub_rows = await self.wg.get_account_ships_stats(
                    realm,
                    account_id,
                    extra=None,
                    fields="ship_id,pvp.battles",
                    priority=PRIORITY_DISCORD,
                    use_cache=True,
                )
                port_set = set(clean_ids)
                played_not_in_port = [
                    int(r["ship_id"])
                    for r in pub_rows
                    if int(r.get("ship_id") or 0) not in port_set
                    and int(((r.get("pvp") or {}).get("battles")) or 0) > 0
                ]
                if played_not_in_port:
                    meta_map = self.repo.get_ships_map(played_not_in_port)
                    for sid in played_not_in_port:
                        sm = meta_map.get(sid)
                        if sm and 5 <= sm.tier <= 10 and not sm.is_premium and not sm.is_special:
                            sold_tech_tree_ids.append(sid)
            except WGApiError:
                pass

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
                fetched_at=int(meta.get("fetched_at") or time.time()),
                cache_ttl_s=int(meta.get("cache_ttl_s") or 600),
                ship_ids=clean_ids,
                excluded=excluded,
                sold_tech_tree_ids=sorted(sold_tech_tree_ids),
                currencies=currencies,
                caveats=caveats,
                hidden_profile=False,
            )

        # Approximate public fallback (never returns currencies)
        caveats.append("zero_battle_ships_missing")
        raw_pub_ids: list[int] = []
        try:
            acct_map = await self.wg.get_accounts_info_batch(
                realm,
                [account_id],
                fields="nickname,hidden_profile",
                priority=PRIORITY_DISCORD,
            )
            info = acct_map.get(account_id) or {}
            if info.get("nickname"):
                nickname = str(info["nickname"])
            if info.get("hidden_profile"):
                hidden_profile = True
                caveats.append("hidden_profile")
            else:
                rows = await self.wg.get_account_ships_stats(
                    realm,
                    account_id,
                    extra=None,
                    fields="ship_id,pvp.battles",
                    priority=PRIORITY_DISCORD,
                    use_cache=True,
                )
                raw_pub_ids = [int(r["ship_id"]) for r in rows if int(r.get("ship_id") or 0) > 0]
        except WGApiError:
            pass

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
            fetched_at=int(time.time()),
            cache_ttl_s=900,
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
