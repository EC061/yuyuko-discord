"""Live in-game radar ingest and owner-scoped post-game summary endpoints."""

from __future__ import annotations

import time
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from wows_bot.api.app import ApiContainer, get_approved_account, get_container
from wows_bot.config import normalize_realm
from wows_bot.db.accounts_repo import AppAccount
from wows_bot.services.replay_results import ReplayResultsError

router = APIRouter(prefix="/radar", tags=["radar"])


class VehiclePayload(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    ship_id: int = Field(ge=0)
    relation: int = Field(ge=0, le=2)


class RadarIngestRequest(BaseModel):
    realm: str = Field(min_length=2, max_length=16)
    map_name: str = Field(default="", max_length=128)
    map_display_name: str = Field(default="", max_length=128)
    match_group: str = Field(default="pvp", max_length=64)
    game_logic: str = Field(default="", max_length=64)
    started_at: int | None = None
    vehicles: list[VehiclePayload] = Field(min_length=1, max_length=40)
    lang: str | None = None
    force_refresh: bool = False
    skip_postgame: bool = False


@router.post("/ingest")
async def ingest_live_match(
    body: RadarIngestRequest,
    account: AppAccount = Depends(get_approved_account),
    container: ApiContainer = Depends(get_container),
) -> dict[str, Any]:
    realm = normalize_realm(body.realm)
    if realm is None:
        raise HTTPException(status_code=400, detail="invalid_realm")

    if not container.auth.rate_limiter.allow(
        f"radar:{account.id}",
        limit=container.settings.radar_quota_per_hour,
        window_seconds=3600,
    ):
        raise HTTPException(status_code=429, detail="radar_quota_exceeded")

    lang = body.lang if body.lang in ("zh", "en") else container.repo.resolve_language(
        user_id=account.binding_owner_id,
        fallback=container.settings.default_language,
    )
    started_at = int(body.started_at or time.time())
    try:
        match = await container.radar.ingest_live_match(
            owner_account_id=account.id,
            realm=realm,
            map_name=body.map_name,
            map_display_name=body.map_display_name,
            match_group=body.match_group,
            game_logic=body.game_logic,
            started_at=started_at,
            vehicles=[v.model_dump() for v in body.vehicles],
            lang=lang,
            force_refresh=body.force_refresh,
            skip_postgame=body.skip_postgame,
        )
    except RuntimeError as exc:
        if str(exc) == "radar_ingest_already_in_progress":
            raise HTTPException(status_code=429, detail=str(exc)) from exc
        raise HTTPException(status_code=500, detail="radar_ingest_failed") from exc
    return {"match": match}


@router.get("/matches")
async def list_matches(
    limit: int = Query(default=25, ge=1, le=100),
    account: AppAccount = Depends(get_approved_account),
    container: ApiContainer = Depends(get_container),
) -> dict[str, Any]:
    matches = container.accounts.list_live_matches_for_owner(account.id, limit=limit)
    # Strip heavy pre_ship_snapshot blobs from list summary view
    compact = []
    for m in matches:
        self_p = next((p for p in m["players"] if p.get("is_self")), None)
        compact.append(
            {
                "id": m["id"],
                "realm": m["realm"],
                "map_name": m["map_name"],
                "map_display_name": m["map_display_name"],
                "match_group": m["match_group"],
                "started_at": m["started_at"],
                "ended_at": m["ended_at"],
                "status": m["status"],
                "outcome": m["outcome"],
                "coverage": m["coverage"],
                "summary": m["summary"],
                "player_count": len(m["players"]),
                "self_ship_tier": int(self_p.get("ship_tier") or 0) if self_p else 0,
                "self_ship_name_zh": str(self_p.get("ship_name_zh") or "") if self_p else "",
                "self_ship_name_en": str(self_p.get("ship_name_en") or "") if self_p else "",
            }
        )
    return {"matches": compact}


@router.get("/matches/{match_id}")
async def get_match_detail(
    match_id: str,
    account: AppAccount = Depends(get_approved_account),
    container: ApiContainer = Depends(get_container),
) -> dict[str, Any]:
    match = container.accounts.get_live_match_for_owner(match_id, account.id)
    if match is None:
        raise HTTPException(status_code=404, detail="match_not_found")
    # Strip internal pre_ship_snapshot dict before returning to client
    cleaned_players = [{k: v for k, v in p.items() if k != "pre_ship_snapshot"} for p in match["players"]]
    return {"match": {**match, "players": cleaned_players}}


@router.post("/matches/{match_id}/finalize")
async def trigger_postgame(
    match_id: str,
    account: AppAccount = Depends(get_approved_account),
    container: ApiContainer = Depends(get_container),
) -> dict[str, Any]:
    existing = container.accounts.get_live_match_for_owner(match_id, account.id)
    if existing is None:
        raise HTTPException(status_code=404, detail="match_not_found")
    if not container.auth.rate_limiter.allow(
        f"finalize:{account.id}:{match_id}", limit=1, window_seconds=15.0
    ) or not container.auth.rate_limiter.allow(
        f"finalize_owner:{account.id}", limit=6, window_seconds=60.0
    ):
        raise HTTPException(status_code=429, detail="finalize_cooldown_active")
    lang = container.repo.resolve_language(
        user_id=account.binding_owner_id,
        fallback=container.settings.default_language,
    )
    queued = container.radar.trigger_postgame_check(match_id, account.id, lang=lang)
    match = container.accounts.get_live_match_for_owner(match_id, account.id)
    if match is None:
        raise HTTPException(status_code=404, detail="match_not_found")
    return {"queued": queued, "status": match["status"]}


class ReplayResultsRequest(BaseModel):
    client_version: str = Field(min_length=3, max_length=64)
    results: dict[str, Any]


@router.post("/matches/{match_id}/replay-results")
async def upload_replay_results(
    match_id: str,
    body: ReplayResultsRequest,
    account: AppAccount = Depends(get_approved_account),
    container: ApiContainer = Depends(get_container),
) -> dict[str, Any]:
    """Exact end-of-battle results extracted from the uploader's own `.wowsreplay`."""
    if not container.auth.rate_limiter.allow(f"replay_results:{account.id}", limit=20, window_seconds=3600):
        raise HTTPException(status_code=429, detail="replay_results_quota_exceeded")
    players = body.results.get("playersPublicInfo")
    if not isinstance(players, dict) or not (1 <= len(players) <= 64):
        raise HTTPException(status_code=422, detail="invalid_replay_results")
    lang = container.repo.resolve_language(
        user_id=account.binding_owner_id,
        fallback=container.settings.default_language,
    )
    try:
        match = await container.radar.ingest_replay_results(
            match_id=match_id,
            owner_account_id=account.id,
            client_version=body.client_version,
            results=body.results,
            lang=lang,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail="match_not_found") from exc
    except ReplayResultsError as exc:
        raise HTTPException(status_code=422, detail=f"replay_results_rejected:{exc}") from exc
    return {"match": match}
