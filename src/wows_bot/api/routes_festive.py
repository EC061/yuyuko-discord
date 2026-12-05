"""Festive Snowflakes, Santa Ship Pool, Simulator & Smart Acquisition Optimizer routes."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from wows_bot.api.app import ApiContainer, get_approved_account, get_container
from wows_bot.clients.wg_api import WGApiError
from wows_bot.config import CurrencyCode, Realm, normalize_realm
from wows_bot.db.accounts_repo import AppAccount
from wows_bot.services.festive.service import FestiveService
from wows_bot.services.queries import QueryNotFoundError

router = APIRouter(tags=["festive"])


def _require_festive(container: ApiContainer) -> FestiveService:
    if container.festive is None:
        raise HTTPException(status_code=503, detail="festive_service_unavailable")
    return container.festive


def _owner_keys(account: AppAccount) -> tuple[str, str | None]:
    primary = account.binding_owner_id
    fallback = f"app:{account.id}" if account.discord_user_id else None
    return primary, fallback


def _cached_clan_tag(
    container: ApiContainer,
    realm: Realm,
    account_id: int,
    *,
    force_refresh: bool = False,
) -> str | None:
    """Read clan tag from lightweight SQLite cache only; PortResolver fetches live clan when needed."""
    if force_refresh:
        return None
    clan_getter = getattr(container.repo, "get_account_stats_cache_clan", None)
    if callable(clan_getter):
        found, clan = clan_getter(realm, account_id)
        if found:
            return str(clan["tag"]) if isinstance(clan, dict) and clan.get("tag") else None
    tracked = container.repo.get_tracked_account(realm, account_id)
    if tracked is not None and (tracked.clan_tag is not None or tracked.baseline_seeded):
        return str(tracked.clan_tag) if tracked.clan_tag else None
    return None


async def _resolve_festive_target(
    account: AppAccount,
    container: ApiContainer,
    realm_param: str | None,
    nickname_param: str | None,
    account_id_param: int | None,
    *,
    force_refresh: bool = False,
) -> tuple[Realm, int, str, str | None, bool]:
    """Return (realm, wg_account_id, nickname, clan_tag, is_caller_owned)."""
    primary, fallback = _owner_keys(account)
    if realm_param and account_id_param:
        realm = normalize_realm(realm_param)
        if realm is None:
            raise HTTPException(status_code=400, detail="invalid_realm")
        is_owned = bool(
            container.wg_auth is not None
            and container.wg_auth.repo.get_for_owner(primary, realm, account_id_param, fallback_owner_key=fallback)
            is not None
        )
        bindings = container.repo.list_bindings(primary)
        matched_b = next((b for b in bindings if b.realm == realm and b.account_id == account_id_param), None)
        nick = matched_b.nickname if matched_b else f"Player_{account_id_param}"
        clan_tag = _cached_clan_tag(container, realm, account_id_param, force_refresh=force_refresh)
        return realm, account_id_param, nick, clan_tag, is_owned

    if realm_param and nickname_param:
        realm = normalize_realm(realm_param)
        if realm is None:
            raise HTTPException(status_code=400, detail="invalid_realm")
        try:
            aid, nick = await container.queries.search_player(realm, nickname_param)
        except QueryNotFoundError as exc:
            raise HTTPException(status_code=404, detail="player_not_found") from exc
        except WGApiError as exc:
            raise HTTPException(status_code=502, detail="wg_api_error") from exc
        is_owned = bool(
            container.wg_auth is not None
            and container.wg_auth.repo.get_for_owner(primary, realm, aid, fallback_owner_key=fallback) is not None
        )
        clan_tag = _cached_clan_tag(container, realm, aid, force_refresh=force_refresh)
        return realm, aid, nick, clan_tag, is_owned

    binding = container.repo.get_default_binding(primary)
    if binding is None:
        # Check if user has any WG authorization even without a manual binding
        if container.wg_auth is not None:
            auths = container.wg_auth.repo.list_for_owner(primary, fallback_owner_key=fallback)
            if auths:
                a0 = auths[0]
                clan_tag = _cached_clan_tag(container, a0.realm, a0.wg_account_id, force_refresh=force_refresh)
                return a0.realm, a0.wg_account_id, a0.nickname, clan_tag, True
        raise HTTPException(status_code=404, detail="no_bound_wows_account")

    is_owned = bool(
        container.wg_auth is not None
        and container.wg_auth.repo.get_for_owner(primary, binding.realm, binding.account_id, fallback_owner_key=fallback)
        is not None
    )
    clan_tag = _cached_clan_tag(container, binding.realm, binding.account_id, force_refresh=force_refresh)
    return binding.realm, binding.account_id, binding.nickname, clan_tag, is_owned


class SimulateRequest(BaseModel):
    season_id: str | None = Field(default=None, max_length=16)
    owned_ship_ids: list[int] = Field(default_factory=list, max_length=1200)
    wishlist_ship_ids: list[int] = Field(default_factory=list, max_length=60)
    box_counts: dict[str, int] = Field(default_factory=dict)
    pity_counters: dict[str, int] = Field(default_factory=dict)
    reinvest_doubloons: bool = False
    reinvest_container: Literal["santas_mega_gift", "santas_gift"] = "santas_mega_gift"
    initial_doubloons: int = Field(default=0, ge=0, le=50_000_000)
    trials: int = Field(default=5000, ge=100, le=10000)
    seed: int = Field(default=20261201, ge=0, le=2_147_483_647)


class OptimizeWalletInput(BaseModel):
    cash_budget_minor: int = Field(default=0, ge=0, le=100_000_000)
    doubloons: int = Field(default=0, ge=0, le=50_000_000)
    coal: int = Field(default=0, ge=0, le=50_000_000)
    steel: int = Field(default=0, ge=0, le=5_000_000)
    credits: int = Field(default=0, ge=0, le=50_000_000_000)
    free_xp: int = Field(default=0, ge=0, le=100_000_000)
    research_points: int = Field(default=0, ge=0, le=5_000_000)
    community_tokens: int = Field(default=0, ge=0, le=5_000_000)
    festive_tokens: int = Field(default=0, ge=0, le=500)
    has_resource_coupon_25: bool = True
    has_doubloon_coupon_25: bool = True


class OptimizeRequest(BaseModel):
    season_id: str | None = Field(default=None, max_length=16)
    owned_ship_ids: list[int] = Field(default_factory=list, max_length=1200)
    wishlist_ship_ids: list[int] = Field(default_factory=list, max_length=60)
    sold_tech_tree_ships: list[dict[str, Any]] = Field(default_factory=list, max_length=300)
    wallet: OptimizeWalletInput = Field(default_factory=OptimizeWalletInput)
    currency: CurrencyCode = "USD"
    custom_prices_minor: dict[str, int] = Field(default_factory=dict)
    pity_counters: dict[str, int] = Field(default_factory=dict)
    goal: Literal["max_ships", "snipe_wishlist", "clear_pool"] = "max_ships"
    payment_path: Literal["doubloons", "real_money"] = "real_money"
    birthday_coupon_mode: Literal["none", "doubloon_topup", "cash_bundle"] = "none"
    birthday_topup_dubs: int = Field(default=75000, ge=0, le=75000)
    starting_dub_valuation: Literal["sunk", "birthday", "standard"] = "standard"
    allow_steel_scrub: bool = False
    allow_steel_to_coal: bool = False
    steel_reserve_goal: int = Field(default=0, ge=0, le=5_000_000)
    include_rb_reset_advice: bool = False
    rb_has_double_bonus: bool = True
    researched_unbought_t10_count: int = Field(default=0, ge=0, le=100)


@router.get("/festive/catalog")
async def festive_catalog(
    season: str | None = Query(default=None, max_length=16),
    _: AppAccount = Depends(get_approved_account),
    container: ApiContainer = Depends(get_container),
) -> dict[str, Any]:
    svc = _require_festive(container)
    try:
        data = svc.get_catalog(season)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="season_not_found") from exc
    return {
        "default_season": svc.catalogs.default_season_id,
        "available_seasons": svc.catalogs.available_seasons,
        "catalog": data,
    }


@router.get("/festive/snapshot")
async def festive_snapshot(
    season: str | None = Query(default=None, max_length=16),
    realm: str | None = Query(default=None, max_length=16),
    nickname: str | None = Query(default=None, max_length=64),
    account_id: int | None = Query(default=None, ge=1),
    refresh: bool = Query(default=False),
    clan_coal_pct: int | None = Query(default=None, ge=0, le=10),
    clan_steel_pct: int | None = Query(default=None, ge=0, le=10),
    clan_rp_pct: int | None = Query(default=None, ge=0, le=5),
    account: AppAccount = Depends(get_approved_account),
    container: ApiContainer = Depends(get_container),
) -> dict[str, Any]:
    if not container.auth.rate_limiter.allow(f"festive_snap:acc:{account.id}", limit=30, window_seconds=60):
        raise HTTPException(status_code=429, detail="rate_limit_exceeded")
    if refresh and not container.auth.rate_limiter.allow(f"festive_ref:acc:{account.id}", limit=1, window_seconds=60):
        raise HTTPException(status_code=429, detail="port_refresh_cooldown", headers={"Retry-After": "60"})

    svc = _require_festive(container)
    t_realm, t_aid, t_nick, t_clan, is_owned = await _resolve_festive_target(
        account, container, realm, nickname, account_id, force_refresh=refresh
    )
    primary, fallback = _owner_keys(account)
    try:
        return await svc.build_snapshot(
            realm=t_realm,
            account_id=t_aid,
            nickname=t_nick,
            clan_tag=t_clan,
            season_id=season,
            caller_owner_key=primary if is_owned else None,
            caller_fallback_owner_key=fallback if is_owned else None,
            allow_private=is_owned,
            include_wallet=is_owned,
            force_refresh=refresh,
            clan_coal_pct=clan_coal_pct,
            clan_steel_pct=clan_steel_pct,
            clan_rp_pct=clan_rp_pct,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="season_not_found") from exc


@router.post("/festive/simulate")
async def festive_simulate(
    body: SimulateRequest,
    account: AppAccount = Depends(get_approved_account),
    container: ApiContainer = Depends(get_container),
) -> dict[str, Any]:
    if not container.auth.rate_limiter.allow(f"festive_sim:acc:{account.id}", limit=20, window_seconds=60):
        raise HTTPException(status_code=429, detail="rate_limit_exceeded")
    svc = _require_festive(container)
    try:
        return await svc.run_simulation(
            season_id=body.season_id,
            owned_ship_ids=body.owned_ship_ids,
            wishlist_ship_ids=body.wishlist_ship_ids,
            box_counts=body.box_counts,
            pity_counters=body.pity_counters,
            reinvest_doubloons=body.reinvest_doubloons,
            reinvest_container=body.reinvest_container,
            initial_doubloons=body.initial_doubloons,
            trials=body.trials,
            seed=body.seed,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="season_not_found") from exc
    except TimeoutError as exc:
        raise HTTPException(status_code=504, detail="simulation_timeout") from exc


@router.post("/festive/optimize")
async def festive_optimize(
    body: OptimizeRequest,
    account: AppAccount = Depends(get_approved_account),
    container: ApiContainer = Depends(get_container),
) -> dict[str, Any]:
    if not container.auth.rate_limiter.allow(f"festive_opt:acc:{account.id}", limit=20, window_seconds=60):
        raise HTTPException(status_code=429, detail="rate_limit_exceeded")
    svc = _require_festive(container)
    try:
        return await svc.run_optimization(
            season_id=body.season_id,
            owned_ship_ids=body.owned_ship_ids,
            wishlist_ship_ids=body.wishlist_ship_ids,
            sold_tech_tree_ships=body.sold_tech_tree_ships,
            wallet=body.wallet.model_dump(),
            currency=body.currency,
            custom_prices_minor=body.custom_prices_minor,
            pity_counters=body.pity_counters,
            goal=body.goal,
            payment_path=body.payment_path,
            birthday_coupon_mode=body.birthday_coupon_mode,
            birthday_topup_dubs=body.birthday_topup_dubs,
            starting_dub_valuation=body.starting_dub_valuation,
            allow_steel_scrub=body.allow_steel_scrub,
            allow_steel_to_coal=body.allow_steel_to_coal,
            steel_reserve_goal=body.steel_reserve_goal,
            include_rb_reset_advice=body.include_rb_reset_advice,
            rb_has_double_bonus=body.rb_has_double_bonus,
            researched_unbought_t10_count=body.researched_unbought_t10_count,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="season_not_found") from exc
    except TimeoutError as exc:
        raise HTTPException(status_code=504, detail="optimization_timeout") from exc
