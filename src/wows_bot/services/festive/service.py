"""High-level Festive Snowflakes, Santa Ship Pool, Simulator & Optimizer service facade."""

from __future__ import annotations

import asyncio
from typing import Any

from wows_bot.clients.wg_api import WGApiClient
from wows_bot.config import CurrencyCode, Realm
from wows_bot.db.repository import Repository
from wows_bot.services.festive.catalog import FestiveCatalogLoader
from wows_bot.services.festive.engine import (
    POOL_KEYS,
    compute_effective_pool_rates,
    compute_snowflakes,
    optimize_acquisition,
    simulate_containers,
)
from wows_bot.services.festive.port_resolver import PortResolver, ResolvedPort
from wows_bot.services.wg_auth import WgAuthService

CPU_SEMAPHORE_CONCURRENCY = 2
CPU_TASK_TIMEOUT_SECONDS = 8.0


class FestiveService:
    """Orchestrates catalog hydration, port resolution, Snowflake/Pool payloads, and bounded compute."""

    def __init__(
        self,
        repo: Repository,
        wg: WGApiClient,
        wg_auth: WgAuthService | None,
        catalog_loader: FestiveCatalogLoader | None = None,
    ) -> None:
        self.repo = repo
        self.wg = wg
        self.wg_auth = wg_auth
        self.catalogs = catalog_loader or FestiveCatalogLoader()
        self.resolver = PortResolver(repo, wg, wg_auth)
        self._cpu_sem = asyncio.Semaphore(CPU_SEMAPHORE_CONCURRENCY)

    def get_catalog(self, season_id: str | None = None) -> dict[str, Any]:
        return self.catalogs.get_season(season_id)

    async def cancel_background_tasks(self) -> None:
        await self.resolver.cancel_background_tasks()

    async def build_snapshot(
        self,
        *,
        realm: Realm,
        account_id: int,
        nickname: str,
        clan_tag: str | None = None,
        season_id: str | None = None,
        caller_owner_key: str | None = None,
        caller_fallback_owner_key: str | None = None,
        allow_private: bool = True,
        include_wallet: bool = True,
        force_refresh: bool = False,
        clan_coal_pct: int | None = None,
        clan_steel_pct: int | None = None,
        clan_rp_pct: int | None = None,
    ) -> dict[str, Any]:
        catalog = self.get_catalog(season_id)
        port = await self.resolver.resolve(
            realm=realm,
            account_id=account_id,
            nickname=nickname,
            clan_tag=clan_tag,
            caller_owner_key=caller_owner_key,
            caller_fallback_owner_key=caller_fallback_owner_key,
            allow_private=allow_private,
            force_refresh=force_refresh,
            include_wallet=include_wallet,
        )
        return self._hydrate_snapshot(
            catalog=catalog,
            port=port,
            clan_coal_pct=clan_coal_pct,
            clan_steel_pct=clan_steel_pct,
            clan_rp_pct=clan_rp_pct,
        )

    def _hydrate_snapshot(
        self,
        *,
        catalog: dict[str, Any],
        port: ResolvedPort,
        clan_coal_pct: int | None,
        clan_steel_pct: int | None,
        clan_rp_pct: int | None,
    ) -> dict[str, Any]:
        santa_pools = catalog["santa_pools"]
        golden_cfg = catalog["nested_containers"]["golden_gift"]
        bf_cfg = golden_cfg.get("exhaustion_branch") or {}
        # Pool ownership: port ships plus catalog-listed ships the encyclopedia doesn't know yet
        # (excluded as "unknown" only so they stay out of Snowflake tier counts).
        catalog_pool_ids = {int(i["ship_id"]) for pk in POOL_KEYS for i in santa_pools[pk]}
        catalog_pool_ids |= {int(sid) for grp in golden_cfg["ship_groups"].values() for sid in grp["ship_ids"]}
        if bf_cfg.get("ship_id"):
            catalog_pool_ids.add(int(bf_cfg["ship_id"]))
        unknown_owned = {
            int(e["ship_id"]) for e in (port.excluded or []) if e.get("reason") == "unknown"
        } & catalog_pool_ids
        owned_set = set(port.ship_ids) | unknown_owned
        fallback_ships = catalog.get("fallback_ships") or {}

        # Collect all ship_ids for one single SQLite IN(...) query
        all_ids: set[int] = set(port.ship_ids) | set(port.sold_tech_tree_ids)
        for pk in POOL_KEYS:
            for item in santa_pools[pk]:
                all_ids.add(int(item["ship_id"]))
        for grp in golden_cfg["ship_groups"].values():
            for sid in grp["ship_ids"]:
                all_ids.add(int(sid))
        if bf_cfg.get("ship_id"):
            all_ids.add(int(bf_cfg["ship_id"]))

        ships_map = self.repo.get_ships_map(list(all_ids))

        # Tier counts for Snowflakes (V..XI)
        tier_counts: dict[int, int] = {t: 0 for t in range(5, 12)}
        for sid in port.ship_ids:
            sm = ships_map.get(sid)
            if sm and 5 <= sm.tier <= 11:
                tier_counts[sm.tier] += 1

        default_clan = 10 if port.clan_tag else 0
        snowflakes = compute_snowflakes(
            catalog,
            tier_counts=tier_counts,
            total_port_ships=len(port.ship_ids),
            clan_coal_pct=default_clan if clan_coal_pct is None else clan_coal_pct,
            clan_steel_pct=default_clan if clan_steel_pct is None else clan_steel_pct,
            clan_rp_pct=(5 if port.clan_tag else 0) if clan_rp_pct is None else clan_rp_pct,
        )

        def _ship_display(sid: int) -> dict[str, Any]:
            sm = ships_map.get(sid)
            fb = fallback_ships.get(str(sid)) or {}
            if sm is not None:
                return {
                    "name_en": sm.name_en,
                    "name_zh": sm.name_zh,
                    "tier": sm.tier,
                    "ship_type": sm.ship_type,
                    "nation": sm.nation,
                    "icon_small": sm.icon_small or fb.get("icon_small") or "",
                    "icon_medium": sm.icon_medium or sm.icon_small or fb.get("icon_small") or "",
                }
            return {
                "name_en": str(fb.get("name_en") or f"Ship-{sid}"),
                "name_zh": str(fb.get("name_zh") or fb.get("name_en") or f"Ship-{sid}"),
                "tier": int(fb.get("tier") or 0),
                "ship_type": str(fb.get("ship_type") or ""),
                "nation": str(fb.get("nation") or ""),
                "icon_small": str(fb.get("icon_small") or ""),
                "icon_medium": str(fb.get("icon_small") or ""),
            }

        pools_hydrated: dict[str, list[dict[str, Any]]] = {}
        remaining_counts: dict[str, int] = {}
        total_pool_ships = 0
        total_owned_pool_ships = 0

        for pk in POOL_KEYS:
            items: list[dict[str, Any]] = []
            rem = 0
            for entry in santa_pools[pk]:
                sid = int(entry["ship_id"])
                is_owned = sid in owned_set
                if not is_owned:
                    rem += 1
                else:
                    total_owned_pool_ships += 1
                total_pool_ships += 1
                disp = _ship_display(sid)
                items.append(
                    {
                        "ship_id": sid,
                        "pool": pk,
                        **disp,
                        "owned": is_owned,
                        "acquisition": {
                            "armory_coal": entry.get("armory_coal"),
                            "armory_doubloons": entry.get("armory_doubloons"),
                            "armory_steel": entry.get("armory_steel"),
                            "armory_free_xp": entry.get("armory_free_xp"),
                            "armory_rb": entry.get("armory_rb"),
                            "resource_coupon_eligible": bool(entry.get("resource_coupon_eligible")),
                            "doubloon_coupon_eligible": bool(entry.get("doubloon_coupon_eligible")),
                            "crate_only": bool(entry.get("crate_only")),
                        },
                    }
                )
            # Show unowned first (matching Yuyuko screenshot UX where unowned ships lead in full color!)
            items.sort(key=lambda x: (x["owned"], -x["tier"], x["name_en"]))
            pools_hydrated[pk] = items
            remaining_counts[pk] = rem

        golden_hydrated: list[dict[str, Any]] = []
        for grp_name, grp in golden_cfg["ship_groups"].items():
            for sid in grp["ship_ids"]:
                disp = _ship_display(int(sid))
                golden_hydrated.append(
                    {
                        "ship_id": int(sid),
                        "pool": "golden",
                        "group": grp_name,
                        **disp,
                        "owned": int(sid) in owned_set,
                    }
                )

        # New Jersey BF: reachable only through the Golden Gift's Battle Forged branch.
        battle_forged_ship: dict[str, Any] | None = None
        if bf_cfg.get("ship_id"):
            bf_sid = int(bf_cfg["ship_id"])
            bf_disp = _ship_display(bf_sid)
            if bf_sid not in ships_map and not (fallback_ships.get(str(bf_sid)) or {}).get("name_en"):
                fallback_name = str(bf_cfg.get("ship_name_en") or f"Ship-{bf_sid}")
                bf_disp["name_en"] = bf_disp["name_zh"] = fallback_name
            battle_forged_ship = {"ship_id": bf_sid, **bf_disp, "owned": bf_sid in owned_set}

        sold_tt_hydrated = [
            {"ship_id": sid, **_ship_display(sid)}
            for sid in port.sold_tech_tree_ids
        ]

        rates_by_container = {
            cid: compute_effective_pool_rates(catalog, cid, remaining_counts)
            for cid in ("santas_gift", "santas_mega_gift", "santas_ultra_gift")
        }

        progress_pct = round((total_owned_pool_ships / total_pool_ships) * 100.0, 2) if total_pool_ships else 0.0

        return {
            "season": {
                "season_id": catalog["season_id"],
                "patch": catalog["patch"],
                "title_zh": catalog["title_zh"],
                "title_en": catalog["title_en"],
                "rollover_rule": catalog.get("rollover_rule", "proportional"),
                "currencies": catalog["currencies"],
                "birthday_coupon": catalog["birthday_coupon"],
                "coupons": catalog["coupons"],
                "containers": catalog["containers"],
                "nested_containers": catalog["nested_containers"],
                "stochastic_containers": catalog.get("stochastic_containers") or {},
                "tech_tree_estimates": catalog["tech_tree_estimates"],
            },
            "target": {
                "realm": port.realm,
                "account_id": port.account_id,
                "nickname": port.nickname,
                "clan_tag": port.clan_tag,
                "mode": port.mode,
                "auth_status": port.auth_status,
                "stale": port.stale,
                "refreshing": port.refreshing,
                "fetched_at": port.fetched_at,
                "cache_ttl_s": port.cache_ttl_s,
                "hidden_profile": port.hidden_profile,
                "caveats": port.caveats,
                "excluded_count": len(port.excluded),
            },
            "private_wallet": port.currencies,
            "sold_tech_tree_ships": sold_tt_hydrated,
            "snowflakes": snowflakes,
            "santa_pool": {
                "total_ships": total_pool_ships,
                "owned_ships": total_owned_pool_ships,
                "remaining_ships": total_pool_ships - total_owned_pool_ships,
                "progress_pct": progress_pct,
                "rates": rates_by_container,
                "pools": pools_hydrated,
                "golden_pool": golden_hydrated,
                "battle_forged_ship": battle_forged_ship,
            },
        }

    async def run_simulation(
        self,
        *,
        season_id: str | None,
        owned_ship_ids: list[int],
        wishlist_ship_ids: list[int],
        box_counts: dict[str, int],
        pity_counters: dict[str, int],
        reinvest_doubloons: bool,
        reinvest_container: str,
        initial_doubloons: int = 0,
        trials: int,
        seed: int,
    ) -> dict[str, Any]:
        catalog = self.get_catalog(season_id)
        async with self._cpu_sem:
            return await asyncio.wait_for(
                asyncio.to_thread(
                    simulate_containers,
                    catalog,
                    owned_ship_ids=set(int(x) for x in owned_ship_ids),
                    wishlist_ship_ids=set(int(x) for x in wishlist_ship_ids),
                    box_counts=box_counts,
                    pity_counters=pity_counters,
                    reinvest_doubloons=reinvest_doubloons,
                    reinvest_container=reinvest_container,
                    initial_doubloons=initial_doubloons,
                    trials=trials,
                    seed=seed,
                ),
                timeout=CPU_TASK_TIMEOUT_SECONDS,
            )

    async def run_optimization(
        self,
        *,
        season_id: str | None,
        owned_ship_ids: list[int],
        wishlist_ship_ids: list[int],
        sold_tech_tree_ships: list[dict[str, Any]],
        wallet: dict[str, Any],
        currency: CurrencyCode,
        custom_prices_minor: dict[str, int],
        pity_counters: dict[str, int],
        goal: str,
        payment_path: str,
        birthday_coupon_mode: str,
        birthday_topup_dubs: int,
        starting_dub_valuation: str,
        allow_steel_scrub: bool,
        allow_steel_to_coal: bool,
        steel_reserve_goal: int,
        include_rb_reset_advice: bool,
        rb_has_double_bonus: bool,
        researched_unbought_t10_count: int,
    ) -> dict[str, Any]:
        catalog = self.get_catalog(season_id)
        async with self._cpu_sem:
            return await asyncio.wait_for(
                asyncio.to_thread(
                    optimize_acquisition,
                    catalog,
                    owned_ship_ids=set(int(x) for x in owned_ship_ids),
                    wishlist_ship_ids=set(int(x) for x in wishlist_ship_ids),
                    sold_tech_tree_ships=sold_tech_tree_ships,
                    wallet=wallet,
                    currency=currency,
                    custom_prices_minor=custom_prices_minor,
                    pity_counters=pity_counters,
                    goal=goal,
                    payment_path=payment_path,
                    birthday_coupon_mode=birthday_coupon_mode,
                    birthday_topup_dubs=birthday_topup_dubs,
                    starting_dub_valuation=starting_dub_valuation,
                    allow_steel_scrub=allow_steel_scrub,
                    allow_steel_to_coal=allow_steel_to_coal,
                    steel_reserve_goal=steel_reserve_goal,
                    include_rb_reset_advice=include_rb_reset_advice,
                    rb_has_double_bonus=rb_has_double_bonus,
                    researched_unbought_t10_count=researched_unbought_t10_count,
                ),
                timeout=CPU_TASK_TIMEOUT_SECONDS,
            )
