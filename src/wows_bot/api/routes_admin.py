"""Admin console analytics routes (Overview; Players & Rating calibration follow)."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field

from wows_bot.api.app import ApiContainer, get_admin_account, get_container
from wows_bot.db.accounts_repo import AppAccount
from wows_bot.services import admin_stats
from wows_bot.services.llm_summary import AI_SUMMARY_SCOPE

router = APIRouter(prefix="/admin", tags=["admin"])

def admin_cache(container: ApiContainer) -> admin_stats.TTLCache:
    """One cache per API container (app instance), so apps sharing a process never see each other's data."""
    cache = container.__dict__.get("_admin_stats_cache")
    if cache is None:
        cache = admin_stats.TTLCache(ttl_seconds=60.0, max_entries=64)
        container.__dict__["_admin_stats_cache"] = cache
    return cache


def calibration_cache(container: ApiContainer) -> admin_stats.TTLCache:
    """Small separate cache for calibration row sets (each can hold thousands of rows)."""
    cache = container.__dict__.get("_admin_calibration_cache")
    if cache is None:
        cache = admin_stats.TTLCache(ttl_seconds=60.0, max_entries=6)
        container.__dict__["_admin_calibration_cache"] = cache
    return cache


def _no_store(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"


def _health(container: ApiContainer) -> dict[str, Any]:
    llm = container.llm_summary
    extra = container.health_provider() if callable(container.health_provider) else {}
    return {
        "process_local": True,
        "llm": {
            "enabled": bool(llm and llm.enabled),
            "model": llm.model if llm else "",
            "circuit_open": bool(llm and llm.is_circuit_open()),
            "consecutive_failures": int(getattr(llm, "_consecutive_failures", 0) or 0) if llm else 0,
        },
        "worker": extra.get("worker"),
        "discord": extra.get("discord"),
    }


@router.get("/stats/overview")
async def admin_stats_overview(
    response: Response,
    window: str = Query(default="7d", pattern=admin_stats.WINDOW_PATTERN),
    account_id: str | None = Query(default=None, min_length=1, max_length=64),
    _: AppAccount = Depends(get_admin_account),
    container: ApiContainer = Depends(get_container),
) -> dict[str, Any]:
    """Platform KPIs (current vs previous window), daily series and health; optionally scoped to one user."""
    _no_store(response)
    try:
        scope = await asyncio.to_thread(admin_stats.owner_scope, container.accounts, account_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="account_not_found") from None
    origin = container.settings.wg_auth_origin

    def compute() -> dict[str, Any]:
        return admin_stats.compute_overview(
            container.accounts, window=window, ai_scope=AI_SUMMARY_SCOPE, wg_origin=origin, scope=scope
        )

    key = ("overview", origin, window, account_id or "", tuple(scope["owner_keys"]) if scope else ())
    data = await admin_cache(container).get_or_compute(key, compute)
    return {**data, "scope": scope, "health": _health(container)}


@router.get("/players")
async def admin_search_players(
    response: Response,
    q: str = Query(default="", max_length=128),
    limit: int = Query(default=25, ge=1, le=50),
    _: AppAccount = Depends(get_admin_account),
    container: ApiContainer = Depends(get_container),
) -> dict[str, Any]:
    """Find app users by name / email / Discord / id or a bound WG nickname / account id (not audited)."""
    _no_store(response)
    players = await asyncio.to_thread(admin_stats.search_players, container.accounts, q, limit)
    return {"players": players}


def _audit_view(container: ApiContainer, admin: AppAccount, target: str, view: str, extra: dict[str, Any]) -> None:
    container.accounts.write_admin_audit(
        target_account_id=target, admin_id=admin.id, action="admin_view_player", detail={"view": view, **extra}
    )


@router.get("/players/{account_id}/stats")
async def admin_player_stats(
    account_id: str,
    response: Response,
    window: str = Query(default="30d", pattern=admin_stats.WINDOW_PATTERN),
    admin: AppAccount = Depends(get_admin_account),
    container: ApiContainer = Depends(get_container),
) -> dict[str, Any]:
    """Per-player statistics from the user's own match history (audited on every successful read)."""
    _no_store(response)
    origin = container.settings.wg_auth_origin

    def compute() -> dict[str, Any]:
        return admin_stats.player_stats(container.accounts, account_id, window=window, ai_scope=AI_SUMMARY_SCOPE)

    try:
        data = await admin_cache(container).get_or_compute(("player_stats", origin, account_id, window), compute)
    except KeyError:
        raise HTTPException(status_code=404, detail="account_not_found") from None
    await asyncio.to_thread(_audit_view, container, admin, account_id, "stats", {"window": window})
    return data


@router.get("/players/{account_id}/matches")
async def admin_player_matches(
    account_id: str,
    response: Response,
    limit: int = Query(default=50, ge=1, le=100),
    before_started: int | None = Query(default=None, ge=0),
    before_id: str | None = Query(default=None, max_length=64),
    admin: AppAccount = Depends(get_admin_account),
    container: ApiContainer = Depends(get_container),
) -> dict[str, Any]:
    """The user's matches, newest first, `(started_at, id)` cursor; no private earnings (audited)."""
    _no_store(response)
    if (before_started is None) != (before_id is None):
        raise HTTPException(status_code=422, detail="cursor_requires_both_fields")
    try:
        data = await asyncio.to_thread(
            admin_stats.player_matches,
            container.accounts,
            account_id,
            ai_scope=AI_SUMMARY_SCOPE,
            limit=limit,
            before_started=before_started,
            before_id=before_id,
        )
    except KeyError:
        raise HTTPException(status_code=404, detail="account_not_found") from None
    await asyncio.to_thread(_audit_view, container, admin, account_id, "matches", {"page": before_id is not None})
    return data


@router.get("/players/{account_id}/summary")
async def admin_player_summary(
    account_id: str,
    response: Response,
    _: AppAccount = Depends(get_admin_account),
    container: ApiContainer = Depends(get_container),
) -> dict[str, Any]:
    """Identity only (label + bindings) to restore a saved player filter; not audited, no statistics."""
    _no_store(response)
    try:
        scope = await asyncio.to_thread(admin_stats.owner_scope, container.accounts, account_id)
    except KeyError:
        raise HTTPException(
            status_code=404, detail="account_not_found", headers={"Cache-Control": "no-store"}
        ) from None
    assert scope is not None
    return {"account_id": scope["account_id"], "label": scope["label"], "bindings": scope["bindings"]}


class WhatIfRequest(BaseModel):
    days: int = Field(default=30, ge=1, le=90)
    account_id: str | None = Field(default=None, min_length=1, max_length=64)
    weights: dict[str, dict[str, Any]]


async def _calibration_data(container: ApiContainer, days: int, account_id: str | None) -> dict[str, Any]:
    if account_id:
        try:
            await asyncio.to_thread(admin_stats.owner_scope, container.accounts, account_id)
        except KeyError:
            raise HTTPException(status_code=404, detail="account_not_found") from None

    def compute() -> dict[str, Any]:
        return admin_stats.calibration_rows(container.accounts, days=days, account_id=account_id)

    return await calibration_cache(container).get_or_compute(("calibration_rows", days, account_id or ""), compute)


@router.get("/rating/calibration")
async def admin_rating_calibration(
    response: Response,
    days: int = Query(default=30, ge=1, le=90),
    account_id: str | None = Query(default=None, min_length=1, max_length=64),
    _: AppAccount = Depends(get_admin_account),
    container: ApiContainer = Depends(get_container),
) -> dict[str, Any]:
    """Distribution of stored v2 ratings by class × signal tier (one row per battle & player)."""
    _no_store(response)
    data = await _calibration_data(container, days, account_id)
    return {"days": days, "account_id": account_id, **admin_stats.calibration_summary(data)}


@router.post("/rating/whatif")
async def admin_rating_whatif(
    body: WhatIfRequest,
    response: Response,
    admin: AppAccount = Depends(get_admin_account),
    container: ApiContainer = Depends(get_container),
) -> dict[str, Any]:
    """Approximate re-score of the same rows with candidate class weights (no model change)."""
    _no_store(response)
    # Validate first: malformed candidates must not spend the quota.
    try:
        weights = admin_stats.validate_weights(body.weights)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    if not container.auth.rate_limiter.allow(f"admin_whatif:{admin.id}", limit=30, window_seconds=3600):
        raise HTTPException(status_code=429, detail="whatif_quota_exceeded")
    data = await _calibration_data(container, body.days, body.account_id)
    result = await asyncio.to_thread(admin_stats.whatif, data, weights)
    return {"days": body.days, "account_id": body.account_id, **result}
