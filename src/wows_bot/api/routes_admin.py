"""Admin console analytics routes (Overview; Players & Rating calibration follow)."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Response

from wows_bot.api.app import ApiContainer, get_admin_account, get_container
from wows_bot.db.accounts_repo import AppAccount
from wows_bot.services import admin_stats

router = APIRouter(prefix="/admin", tags=["admin"])

_OVERVIEW_CACHE = admin_stats.TTLCache(ttl_seconds=60.0, max_entries=64)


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
    window: str = Query(default="7d", pattern="^(24h|7d|30d)$"),
    account_id: str | None = Query(default=None, max_length=64),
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
            container.accounts, window=window, ai_scope=origin, wg_origin=origin, scope=scope
        )

    data = await _OVERVIEW_CACHE.get_or_compute(("overview", window, account_id or ""), compute)
    return {**data, "health": _health(container)}
