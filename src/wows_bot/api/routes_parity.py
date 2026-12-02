"""Discord bot parity endpoints: bindings, follows, cursor feed, stats, rank, clan, roll."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field

from wows_bot.api.app import ApiContainer, get_approved_account, get_container
from wows_bot.clients.wg_api import WGApiError
from wows_bot.config import CurrencyCode, Language, Realm, normalize_realm
from wows_bot.db.accounts_repo import AppAccount
from wows_bot.db.repository import AccountAlreadyBoundError
from wows_bot.services.queries import AmbiguousShipError, HiddenProfileError, QueryNotFoundError


def _enforce_parity_rate_limit(
    account: AppAccount = Depends(get_approved_account),
    container: ApiContainer = Depends(get_container),
) -> None:
    if not container.auth.rate_limiter.allow(
        f"parity:acc:{account.id}", limit=60, window_seconds=60
    ):
        raise HTTPException(status_code=429, detail="rate_limited")


router = APIRouter(tags=["parity"], dependencies=[Depends(_enforce_parity_rate_limit)])


class BindWowsRequest(BaseModel):
    realm: str = Field(min_length=2, max_length=16)
    nickname: str = Field(min_length=1, max_length=64)


class LanguageRequest(BaseModel):
    lang: Language


class CurrencyRequest(BaseModel):
    currency: CurrencyCode


class FollowRequest(BaseModel):
    realm: str = Field(min_length=2, max_length=16)
    nickname: str = Field(min_length=1, max_length=64)


def _require_realm(raw: str) -> Realm:
    realm = normalize_realm(raw)
    if realm is None:
        raise HTTPException(status_code=400, detail="invalid_realm")
    return realm


def _resolve_lang(account: AppAccount, container: ApiContainer, lang_param: str | None) -> Language:
    if lang_param in ("zh", "en"):
        return lang_param  # type: ignore[return-value]
    return container.repo.resolve_language(
        user_id=account.binding_owner_id,
        fallback=container.settings.default_language,
    )


async def _resolve_target(
    account: AppAccount,
    container: ApiContainer,
    realm_param: str | None,
    nickname_param: str | None,
) -> tuple[Realm, int, str]:
    if realm_param and nickname_param:
        realm = _require_realm(realm_param)
        try:
            aid, nick = await container.queries.search_player(realm, nickname_param)
            return realm, aid, nick
        except QueryNotFoundError as exc:
            raise HTTPException(status_code=404, detail="player_not_found") from exc
    binding = container.repo.get_default_binding(account.binding_owner_id)
    if binding is None:
        raise HTTPException(status_code=404, detail="no_bound_wows_account")
    return binding.realm, binding.account_id, binding.nickname


# ------------------------------------------------------------------
# Bindings & Language (Live Bidirectional Sync with Discord Bot!)
# ------------------------------------------------------------------
@router.get("/bindings")
async def list_bindings(
    account: AppAccount = Depends(get_approved_account),
    container: ApiContainer = Depends(get_container),
) -> dict[str, Any]:
    items = container.repo.list_bindings(account.binding_owner_id)
    return {
        "owner_id": account.binding_owner_id,
        "discord_linked": bool(account.discord_user_id),
        "bindings": [
            {
                "id": b.id,
                "realm": b.realm,
                "account_id": b.account_id,
                "nickname": b.nickname,
                "is_default": b.is_default,
            }
            for b in items
        ],
    }


@router.post("/bindings")
async def bind_wows_account(
    body: BindWowsRequest,
    account: AppAccount = Depends(get_approved_account),
    container: ApiContainer = Depends(get_container),
) -> dict[str, Any]:
    realm = _require_realm(body.realm)
    try:
        aid, real_nick = await container.queries.search_player(realm, body.nickname)
    except QueryNotFoundError as exc:
        raise HTTPException(status_code=404, detail="player_not_found") from exc
    except WGApiError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    # Re-read account from DB to prevent stale writes if account was deleted/banned/unapproved during WG lookup
    fresh = container.accounts.get_account_by_id(account.id)
    if fresh is None or not fresh.is_active:
        raise HTTPException(status_code=401, detail="account_not_active")
    if not fresh.is_approved:
        raise HTTPException(status_code=403, detail="account_not_approved")
    owner_id = fresh.binding_owner_id
    try:
        container.repo.bind_account(
            discord_user_id=owner_id,
            realm=realm,
            account_id=aid,
            nickname=real_nick,
            guild_id=None,
            auto_post_channel_id=None,
        )
    except AccountAlreadyBoundError as exc:
        raise HTTPException(status_code=409, detail="account_already_bound") from exc
    if container.repo.dbm.poll_queue is not None:
        container.repo.dbm.poll_queue.enqueue(
            {"type": "fetch_player_diff", "realm": realm, "account_id": aid, "nickname": real_nick}
        )
    return {
        "bound": {"realm": realm, "account_id": aid, "nickname": real_nick},
        "discord_synced": bool(fresh.discord_user_id),
    }


@router.put("/preferences/language")
async def set_language(
    body: LanguageRequest,
    account: AppAccount = Depends(get_approved_account),
    container: ApiContainer = Depends(get_container),
) -> dict[str, str]:
    fresh = container.accounts.get_account_by_id(account.id)
    if fresh is None or not fresh.is_active:
        raise HTTPException(status_code=401, detail="account_not_active")
    if not fresh.is_approved:
        raise HTTPException(status_code=403, detail="account_not_approved")
    container.repo.set_user_language(fresh.binding_owner_id, body.lang)
    return {"lang": body.lang}


@router.put("/preferences/currency")
async def set_currency(
    body: CurrencyRequest,
    account: AppAccount = Depends(get_approved_account),
    container: ApiContainer = Depends(get_container),
) -> dict[str, Any]:
    fresh = container.accounts.get_account_by_id(account.id)
    if fresh is None or not fresh.is_active:
        raise HTTPException(status_code=401, detail="account_not_active")
    if not fresh.is_approved:
        raise HTTPException(status_code=403, detail="account_not_approved")
    if container.wg_auth is None:
        raise HTTPException(status_code=503, detail="preferences_unavailable")
    fallback_owner = f"app:{fresh.id}" if fresh.discord_user_id else None
    updated_at = container.wg_auth.repo.set_preferred_currency(
        fresh.binding_owner_id,
        body.currency,
        fallback_owner_key=fallback_owner,
    )
    return {"currency": body.currency, "updated_at": updated_at}


# ------------------------------------------------------------------
# Personal Follows & Cursor-Based Resumable Battle Feed
# ------------------------------------------------------------------
@router.get("/follows")
async def list_follows(
    account: AppAccount = Depends(get_approved_account),
    container: ApiContainer = Depends(get_container),
) -> dict[str, Any]:
    return {"follows": container.accounts.list_follows(account.id)}


@router.post("/follows")
async def add_follow(
    body: FollowRequest,
    account: AppAccount = Depends(get_approved_account),
    container: ApiContainer = Depends(get_container),
) -> dict[str, Any]:
    realm = _require_realm(body.realm)
    try:
        aid, real_nick = await container.queries.search_player(realm, body.nickname)
    except QueryNotFoundError as exc:
        raise HTTPException(status_code=404, detail="player_not_found") from exc
    except WGApiError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    try:
        container.accounts.add_follow(account.id, realm, aid, real_nick)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if container.repo.dbm.poll_queue is not None:
        container.repo.dbm.poll_queue.enqueue(
            {"type": "fetch_player_diff", "realm": realm, "account_id": aid, "nickname": real_nick}
        )
    return {"follow": {"realm": realm, "account_id": aid, "nickname": real_nick}}


@router.delete("/follows/{realm}/{account_id}")
async def remove_follow(
    realm: str,
    account_id: int,
    account: AppAccount = Depends(get_approved_account),
    container: ApiContainer = Depends(get_container),
) -> dict[str, bool]:
    r = _require_realm(realm)
    container.accounts.remove_follow(account.id, r, account_id)
    return {"ok": True}


@router.get("/stats/feed")
@router.get("/feed")
async def get_battle_feed(
    before_group_id: int | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=50),
    lang: str | None = Query(default=None),
    account: AppAccount = Depends(get_approved_account),
    container: ApiContainer = Depends(get_container),
) -> dict[str, Any]:
    resolved_lang = _resolve_lang(account, container, lang)
    groups = container.accounts.get_battle_feed(
        app_account_id=account.id,
        binding_owner_id=account.binding_owner_id,
        before_group_id=before_group_id,
        limit=limit,
    )
    container.queries.enrich_battle_groups(groups)
    all_sids = list({r["ship_id"] for g in groups for r in g["records"]})
    ships_meta = container.repo.get_ships_map(all_sids)
    for g in groups:
        for r in g["records"]:
            meta = ships_meta.get(r["ship_id"])
            r["ship_name"] = meta.display_name(resolved_lang) if meta else f"#{r['ship_id']}"
            r["ship_type"] = meta.ship_type if meta else ""
            r["ship_icon"] = meta.icon_small if meta else ""
    next_cursor = groups[-1]["id"] if len(groups) == limit else None
    return {"items": groups, "next_cursor": next_cursor}


def _enforce_stats_refresh_limit(account: AppAccount, container: ApiContainer, refresh: bool) -> None:
    if refresh and not container.auth.rate_limiter.allow(
        f"stats_ref:acc:{account.id}", limit=6, window_seconds=60
    ):
        raise HTTPException(status_code=429, detail="stats_refresh_cooldown", headers={"Retry-After": "60"})


# ------------------------------------------------------------------
# Core Stats Parity Endpoints (Backed by Shared QueryService)
# ------------------------------------------------------------------
@router.get("/stats/overview")
async def stats_overview(
    realm: str | None = Query(default=None),
    nickname: str | None = Query(default=None),
    lang: str | None = Query(default=None),
    refresh: bool = Query(default=False),
    fmt: str = Query(default="json", alias="format", pattern="^(json|png)$"),
    account: AppAccount = Depends(get_approved_account),
    container: ApiContainer = Depends(get_container),
):
    _enforce_stats_refresh_limit(account, container, refresh)
    resolved_lang = _resolve_lang(account, container, lang)
    r, aid, nick = await _resolve_target(account, container, realm, nickname)
    try:
        view = await container.queries.get_player_overview(
            r, aid, fallback_nickname=nick, lang=resolved_lang, force_refresh=refresh
        )
    except QueryNotFoundError as exc:
        raise HTTPException(status_code=404, detail=exc.code) from exc
    except HiddenProfileError as exc:
        raise HTTPException(status_code=403, detail="hidden_profile") from exc
    except WGApiError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    if fmt == "png":
        if container.renderer is None:
            raise HTTPException(status_code=503, detail="renderer_unavailable")
        if not container.auth.rate_limiter.allow(
            f"render:{account.id}", limit=1, window_seconds=container.settings.render_api_cooldown_seconds
        ):
            raise HTTPException(status_code=429, detail="render_cooldown_active")
        img = await container.renderer.render_player_overview(view, lang=resolved_lang)
        return Response(content=img, media_type="image/png")
    return view


@router.get("/stats/ship")
async def stats_ship(
    ship_query: str = Query(min_length=1, max_length=64),
    realm: str | None = Query(default=None),
    nickname: str | None = Query(default=None),
    lang: str | None = Query(default=None),
    refresh: bool = Query(default=False),
    account: AppAccount = Depends(get_approved_account),
    container: ApiContainer = Depends(get_container),
) -> dict[str, Any]:
    _enforce_stats_refresh_limit(account, container, refresh)
    resolved_lang = _resolve_lang(account, container, lang)
    r, aid, nick = await _resolve_target(account, container, realm, nickname)
    try:
        ship = container.queries.resolve_ship(ship_query)
        return await container.queries.get_ship_stats(
            r, aid, nick, ship, lang=resolved_lang, force_refresh=refresh
        )
    except AmbiguousShipError as exc:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "ambiguous_ship",
                "choices": [
                    {
                        "ship_id": m.ship_id,
                        "name_zh": m.name_zh,
                        "name_en": m.name_en,
                        "tier": m.tier,
                        "ship_type": m.ship_type,
                    }
                    for m in exc.matches
                ],
            },
        ) from exc
    except HiddenProfileError as exc:
        raise HTTPException(status_code=403, detail="hidden_profile") from exc
    except QueryNotFoundError as exc:
        raise HTTPException(status_code=404, detail=exc.code) from exc
    except WGApiError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.get("/stats/recent")
async def stats_recent(
    days: int = Query(default=7, ge=1, le=365),
    since_date: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    realm: str | None = Query(default=None),
    nickname: str | None = Query(default=None),
    lang: str | None = Query(default=None),
    refresh: bool = Query(default=False),
    account: AppAccount = Depends(get_approved_account),
    container: ApiContainer = Depends(get_container),
) -> dict[str, Any]:
    _enforce_stats_refresh_limit(account, container, refresh)
    resolved_lang = _resolve_lang(account, container, lang)
    r, aid, nick = await _resolve_target(account, container, realm, nickname)
    try:
        view = await container.queries.get_recent_stats(
            r, aid, nick, days=days, since_date=since_date, lang=resolved_lang, force_refresh=refresh
        )
    except HiddenProfileError as exc:
        raise HTTPException(status_code=403, detail="hidden_profile") from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except WGApiError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    if view is None:
        raise HTTPException(status_code=404, detail="no_recent_data")
    return view


@router.get("/stats/last")
async def stats_last(
    realm: str | None = Query(default=None),
    nickname: str | None = Query(default=None),
    lang: str | None = Query(default=None),
    account: AppAccount = Depends(get_approved_account),
    container: ApiContainer = Depends(get_container),
) -> dict[str, Any]:
    resolved_lang = _resolve_lang(account, container, lang)
    r, aid, _ = await _resolve_target(account, container, realm, nickname)
    group = container.queries.get_last_match_group(r, aid)
    if group is None:
        raise HTTPException(status_code=404, detail="no_last_match")
    ships_meta = container.repo.get_ships_map([rec["ship_id"] for rec in group["records"]])
    for rec in group["records"]:
        meta = ships_meta.get(rec["ship_id"])
        rec["ship_name"] = meta.display_name(resolved_lang) if meta else f"#{rec['ship_id']}"
        rec["ship_type"] = meta.ship_type if meta else ""
        rec["ship_icon"] = meta.icon_small if meta else ""
    return group


@router.get("/stats/rank")
@router.get("/stats/ship-rank")
async def stats_ship_rank(
    realm: str = Query(min_length=2, max_length=16),
    ship_query: str = Query(min_length=1, max_length=64),
    lang: str | None = Query(default=None),
    account: AppAccount = Depends(get_approved_account),
    container: ApiContainer = Depends(get_container),
) -> dict[str, Any]:
    r = _require_realm(realm)
    resolved_lang = _resolve_lang(account, container, lang)
    try:
        ship = container.queries.resolve_ship(ship_query)
    except AmbiguousShipError as exc:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "ambiguous_ship",
                "choices": [
                    {"ship_id": m.ship_id, "name_zh": m.name_zh, "name_en": m.name_en, "tier": m.tier}
                    for m in exc.matches
                ],
            },
        ) from exc
    except QueryNotFoundError as exc:
        raise HTTPException(status_code=404, detail=exc.code) from exc

    entries, is_global = await container.queries.get_ship_rank(r, ship)
    return {
        "realm": r,
        "ship": {
            "ship_id": ship.ship_id,
            "name": ship.display_name(resolved_lang),
            "name_zh": ship.name_zh,
            "name_en": ship.name_en,
            "tier": ship.tier,
            "ship_type": ship.ship_type,
            "icon": ship.icon_medium,
        },
        "is_global": is_global,
        "pr_source_label": "yuyuko" if is_global else "wows_numbers",
        "entries": entries,
    }


@router.get("/stats/clan")
async def stats_clan(
    realm: str = Query(min_length=2, max_length=16),
    tag: str = Query(min_length=1, max_length=16),
    account: AppAccount = Depends(get_approved_account),
    container: ApiContainer = Depends(get_container),
) -> dict[str, Any]:
    r = _require_realm(realm)
    try:
        return await container.queries.get_clan_info(r, tag)
    except QueryNotFoundError as exc:
        raise HTTPException(status_code=404, detail=exc.code) from exc
    except WGApiError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.get("/ships/search")
async def search_ships(
    q: str = Query(min_length=1, max_length=64),
    limit: int = Query(default=12, ge=1, le=30),
    _: AppAccount = Depends(get_approved_account),
    container: ApiContainer = Depends(get_container),
) -> dict[str, Any]:
    matches = container.repo.search_ships(q, limit=limit)
    return {
        "ships": [
            {
                "ship_id": s.ship_id,
                "name_zh": s.name_zh,
                "name_en": s.name_en,
                "tier": s.tier,
                "ship_type": s.ship_type,
                "nation": s.nation,
                "icon": s.icon_small,
            }
            for s in matches
        ]
    }


@router.get("/ships/roll")
async def roll_ship(
    tier: int | None = Query(default=None, ge=1, le=11),
    ship_type: str | None = Query(default=None),
    lang: str | None = Query(default=None),
    account: AppAccount = Depends(get_approved_account),
    container: ApiContainer = Depends(get_container),
) -> dict[str, Any]:
    resolved_lang = _resolve_lang(account, container, lang)
    pick = container.queries.roll_random_ship(tier=tier, ship_type=ship_type)
    if pick is None:
        raise HTTPException(status_code=404, detail="roll_empty")
    return {
        "ship_id": pick.ship_id,
        "name": pick.display_name(resolved_lang),
        "name_zh": pick.name_zh,
        "name_en": pick.name_en,
        "tier": pick.tier,
        "ship_type": pick.ship_type,
        "nation": pick.nation,
        "icon": pick.icon_medium,
    }
