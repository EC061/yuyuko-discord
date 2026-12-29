"""Live in-game radar ingest and owner-scoped post-game summary endpoints."""

from __future__ import annotations

import asyncio
import json
import math
import time
import uuid
from datetime import datetime
from typing import Any, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from loguru import logger
from pydantic import BaseModel, Field, ValidationError

from wows_bot.api.app import ApiContainer, get_approved_account, get_container
from wows_bot.config import normalize_realm
from wows_bot.db.accounts_repo import AppAccount
from wows_bot.services.battle_recap import (
    build_recap,
    drop_duplicate_battles,
    recap_entry,
    recap_start,
)
from wows_bot.services.divisions import division_size
from wows_bot.services.llm_prompts import PROMPT_VERSION
from wows_bot.services.llm_summary import LLMSummaryService
from wows_bot.services.match_modes import is_random, is_ranked
from wows_bot.services.postgame_analyzer import (
    FACT_SHEET_SCHEMA_VERSION,
    build_deterministic_summary_v2,
    build_match_fact_sheet,
    compute_battle_key,
    validate_and_derive_timeline,
)
from wows_bot.services.radar import (
    MatchNotFoundError,
    match_roster_key,
    match_summary_for_client,
    serialize_match_for_client,
)
from wows_bot.services.replay_results import ReplayConflictError, ReplayResultsError

router = APIRouter(prefix="/radar", tags=["radar"])

MAX_REPLAY_RESULTS_BODY_BYTES = 4 * 1024 * 1024  # 4 MiB


def _reject_non_finite_json(token: str) -> Any:
    raise ValueError(f"non_finite_json:{token}")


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
        logger.exception("Radar ingest failed for account={} realm={}: {}", account.id, realm, exc)
        raise HTTPException(status_code=500, detail="radar_ingest_failed") from exc
    return {"match": match}


def _self_rating_summary(self_p: dict[str, Any] | None) -> tuple[float | None, str | None]:
    """Displayable self 0–10 rating + color for the history rail (both null unless exact/diluted & finite)."""
    if not self_p or self_p.get("post_status") not in ("exact", "diluted"):
        return None, None
    raw = self_p.get("actual_rating")
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return None, None
    try:
        rating = float(raw)
    except OverflowError:
        return None, None
    if not math.isfinite(rating):
        return None, None
    color = self_p.get("actual_color")
    return rating, color if isinstance(color, str) and color else None


@router.get("/matches/counts")
async def count_matches(
    bounds: str = Query(..., max_length=200, pattern=r"^\d{1,12}(,\d{1,12}){0,7}$"),
    account: AppAccount = Depends(get_approved_account),
    container: ApiContainer = Depends(get_container),
) -> dict[str, Any]:
    """Match counts for the history rail's folded groups: ranges split by strictly ascending epoch `bounds`."""
    edges = [int(b) for b in bounds.split(",")]
    if any(b >= a for a, b in zip(edges[1:], edges, strict=False)):
        raise HTTPException(status_code=422, detail="bounds_not_ascending")
    counts = await asyncio.to_thread(container.accounts.count_live_matches_for_owner, account.id, edges)
    return {"bounds": edges, "counts": counts}


@router.get("/matches")
async def list_matches(
    limit: int = Query(default=25, ge=1, le=100),
    since: int | None = Query(default=None, ge=0),
    until: int | None = Query(default=None, ge=0),
    before_started: int | None = Query(default=None, ge=0),
    before_id: str | None = Query(default=None, max_length=64),
    account: AppAccount = Depends(get_approved_account),
    container: ApiContainer = Depends(get_container),
) -> dict[str, Any]:
    """Owner's matches, newest first. Optional `[since, until)` range and `(before_started, before_id)` cursor."""
    if (before_started is None) != (before_id is None):
        raise HTTPException(status_code=422, detail="cursor_requires_both_fields")
    matches = await asyncio.to_thread(
        container.accounts.list_live_matches_for_owner,
        account.id,
        limit=limit,
        since=since,
        until=until,
        before_started=before_started,
        before_id=before_id,
    )
    await asyncio.to_thread(container.radar.hydrate_teammate_replay_status, matches)
    # Strip heavy pre_ship_snapshot blobs from list summary view
    compact = []
    for m in matches:
        self_p = next((p for p in m["players"] if p.get("is_self")), None)
        self_rating, self_color = _self_rating_summary(self_p)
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
                "summary": match_summary_for_client(m),
                "player_count": len(m["players"]),
                "self_ship_tier": int(self_p.get("ship_tier") or 0) if self_p else 0,
                "self_ship_name_zh": str(self_p.get("ship_name_zh") or "") if self_p else "",
                "self_ship_name_en": str(self_p.get("ship_name_en") or "") if self_p else "",
                "self_actual_rating": self_rating,
                "self_actual_color": self_color,
            }
        )
    return {"matches": compact}


def _load_recap(
    container: ApiContainer, owner_account_id: str, *, since: int, realm: str | None, ranked: bool = False
) -> list[dict[str, Any]]:
    """Own finished random or ranked battles since `since`, one per real battle."""
    in_mode = is_ranked if ranked else is_random
    matches: list[dict[str, Any]] = []
    cursor: tuple[int, str] | None = None
    while True:
        page = container.accounts.list_live_matches_for_owner(
            owner_account_id,
            limit=100,
            since=since,
            before_started=cursor[0] if cursor else None,
            before_id=cursor[1] if cursor else None,
        )
        matches += [
            m for m in page
            if in_mode(m["match_group"])
            and m["outcome"] in ("win", "loss", "draw")
            and (not realm or m["realm"] == realm)
        ]
        if len(page) < 100:
            break
        cursor = (int(page[-1]["started_at"]), str(page[-1]["id"]))
    entries = (recap_entry(m, _own_division_size(container, m)) for m in drop_duplicate_battles(matches))
    return [e for e in entries if e is not None]


def _own_division_size(container: ApiContainer, match: dict[str, Any]) -> int | None:
    """Own division size, read from the stored replay for battles saved before it was kept per player."""
    me = next((p for p in match.get("players") or [] if p.get("is_self")), None)
    if me is None or "division_size" in me:
        return (me or {}).get("division_size")
    arena_id = (match.get("coverage") or {}).get("replay_arena_unique_id")
    if not arena_id or not me.get("account_id"):
        return None
    results = container.accounts.get_replay_results(match_roster_key(match), int(arena_id))
    return division_size((results or {}).get("players") or [], int(me["account_id"]))


@router.get("/recap")
async def get_battle_recap(
    days: int = Query(default=7, ge=1, le=90),
    tz: str = Query(default="UTC", max_length=64),
    realm: str | None = Query(default=None, pattern="^(na|eu|asia)$"),
    mode: Literal["random", "ranked"] = Query(default="random"),
    account: AppAccount = Depends(get_approved_account),
    container: ApiContainer = Depends(get_container),
) -> dict[str, Any]:
    """Random or ranked battles recorded by the radar, per local day: luck, results, divisions and ships."""
    try:
        zone = ZoneInfo(tz)
    except (ZoneInfoNotFoundError, ValueError, OSError) as exc:
        raise HTTPException(status_code=422, detail="invalid_time_zone") from exc
    since = int(recap_start(datetime.now(zone), days).timestamp())
    entries = await asyncio.to_thread(
        _load_recap, container, account.id, since=since, realm=realm, ranked=mode == "ranked"
    )
    return {"mode": mode, **build_recap(entries, tz=zone)}


@router.get("/matches/{match_id}")
async def get_match_detail(
    match_id: str,
    account: AppAccount = Depends(get_approved_account),
    container: ApiContainer = Depends(get_container),
) -> dict[str, Any]:
    match = await asyncio.to_thread(container.accounts.get_live_match_for_owner, match_id, account.id)
    if match is None:
        raise HTTPException(status_code=404, detail="match_not_found")
    await asyncio.to_thread(container.radar.hydrate_teammate_replay_status, [match])
    missing_xp = await asyncio.to_thread(container.radar.hydrate_ship_xp_baselines, match)
    if missing_xp and match.get("realm"):
        container.radar.schedule_vortex_xp_sampling(match["realm"], match.get("players") or [])
    sinkings = await asyncio.to_thread(_battle_sinkings, container, match)
    # Strip internal pre_ship_snapshot dict and enemy earnings before returning to client
    return {"match": {**serialize_match_for_client(match), "sinkings": sinkings}}


def _battle_sinkings(container: ApiContainer, match: dict[str, Any]) -> list[dict[str, int | None]] | None:
    """Who sank when, in order, from the stored replay; None when no replay recorded it."""
    arena_id = (match.get("coverage") or {}).get("replay_arena_unique_id")
    if not arena_id:
        return None
    results = container.accounts.get_replay_results(match_roster_key(match), int(arena_id))
    feed = (results or {}).get("kill_feed")
    if not isinstance(feed, list) or not feed:
        return None
    return [
        {
            "t": int(k["t"]),
            "victim_account_id": k.get("victim_account_db_id"),
            "killer_account_id": k.get("killer_db_id"),
        }
        for k in sorted(feed, key=lambda k: int(k["t"]))
    ]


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


class ReplayUnavailableRequest(BaseModel):
    reason: Literal["replay_incomplete_no_results"] = "replay_incomplete_no_results"
    file_name: str | None = Field(default=None, max_length=180)


@router.post("/matches/{match_id}/replay-unavailable")
async def mark_match_replay_unavailable(
    match_id: str,
    body: ReplayUnavailableRequest | None = None,
    account: AppAccount = Depends(get_approved_account),
    container: ApiContainer = Depends(get_container),
) -> dict[str, Any]:
    """Record that this owner's local replay file concluded without a post-battle results block."""
    if not container.auth.rate_limiter.allow(f"replay_unavailable:{account.id}", limit=30, window_seconds=60):
        raise HTTPException(status_code=429, detail="rate_limit_exceeded")
    req = body or ReplayUnavailableRequest()
    try:
        match = await container.radar.mark_local_replay_unavailable(
            match_id=match_id,
            owner_account_id=account.id,
            reason=req.reason,
            file_name=req.file_name,
        )
    except MatchNotFoundError as exc:
        raise HTTPException(status_code=404, detail="match_not_found") from exc
    return {"match": match}


class ReplayHeaderPayload(BaseModel):
    map_name: str = Field(default="", max_length=128)
    match_group: str = Field(default="", max_length=64)
    started_at: int | None = None


class ReplayResultsRequest(BaseModel):
    client_version: str = Field(min_length=3, max_length=64)
    results: dict[str, Any] | None = None
    results_json: str | None = None
    arena_unique_id: str | None = Field(default=None, max_length=32)
    source: Literal["watcher", "auto_scan", "manual"] | None = None
    replay_header: ReplayHeaderPayload | None = None


@router.post("/matches/{match_id}/replay-results")
async def upload_replay_results(
    match_id: str,
    request: Request,
    account: AppAccount = Depends(get_approved_account),
    container: ApiContainer = Depends(get_container),
) -> dict[str, Any]:
    """Exact end-of-battle results extracted from the uploader's own `.wowsreplay`."""
    if not container.auth.rate_limiter.allow(f"replay_results:{account.id}", limit=20, window_seconds=3600):
        raise HTTPException(
            status_code=429,
            detail="replay_results_quota_exceeded",
            headers={"Retry-After": "600"},
        )

    raw_cl = request.headers.get("content-length")
    if raw_cl is not None:
        try:
            if int(raw_cl) > MAX_REPLAY_RESULTS_BODY_BYTES:
                raise HTTPException(status_code=413, detail="replay_results_too_large")
        except ValueError:
            pass

    buf = bytearray()
    async for chunk in request.stream():
        if not chunk:
            continue
        if len(buf) + len(chunk) > MAX_REPLAY_RESULTS_BODY_BYTES:
            raise HTTPException(status_code=413, detail="replay_results_too_large")
        buf.extend(chunk)

    try:
        raw_payload = json.loads(buf.decode("utf-8"), parse_constant=_reject_non_finite_json)
    except (UnicodeDecodeError, ValueError) as exc:
        raise HTTPException(status_code=422, detail="invalid_replay_results") from exc
    if not isinstance(raw_payload, dict):
        raise HTTPException(status_code=422, detail="invalid_replay_results")
    try:
        body = ReplayResultsRequest.model_validate(raw_payload)
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail="invalid_replay_results") from exc

    parsed_results: dict[str, Any] | None = body.results
    if body.results_json is not None:
        try:
            decoded = json.loads(body.results_json, parse_constant=_reject_non_finite_json)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="invalid_replay_results") from exc
        if not isinstance(decoded, dict):
            raise HTTPException(status_code=422, detail="invalid_replay_results")
        parsed_results = decoded
    if not isinstance(parsed_results, dict):
        raise HTTPException(status_code=422, detail="invalid_replay_results")

    expected_arena_id: int | None = None
    if body.arena_unique_id is not None:
        trimmed_arena = body.arena_unique_id.strip()
        if trimmed_arena:
            if not (trimmed_arena.isascii() and trimmed_arena.isdigit()):
                raise HTTPException(status_code=422, detail="invalid_replay_results")
            expected_arena_id = int(trimmed_arena)

    players = parsed_results.get("playersPublicInfo")
    if not isinstance(players, dict) or not (1 <= len(players) <= 64):
        raise HTTPException(status_code=422, detail="invalid_replay_results")
    common_list = parsed_results.get("commonList")
    if common_list is not None and not isinstance(common_list, list):
        raise HTTPException(status_code=422, detail="invalid_replay_results")
    private_list = parsed_results.get("privateDataList")
    if private_list is not None and not isinstance(private_list, list):
        raise HTTPException(status_code=422, detail="invalid_replay_results")

    lang = container.repo.resolve_language(
        user_id=account.binding_owner_id,
        fallback=container.settings.default_language,
    )
    try:
        match, attachment = await container.radar.ingest_replay_results_detailed(
            match_id=match_id,
            owner_account_id=account.id,
            client_version=body.client_version,
            results=parsed_results,
            lang=lang,
            source=body.source,
            replay_header=body.replay_header.model_dump() if body.replay_header else None,
            expected_arena_unique_id=expected_arena_id,
        )
    except MatchNotFoundError as exc:
        raise HTTPException(status_code=404, detail="match_not_found") from exc
    except ReplayConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ReplayResultsError as exc:
        raise HTTPException(status_code=422, detail=f"replay_results_rejected:{exc}") from exc

    await _maybe_auto_generate_self_summary(container, match_id=match_id, account=account, lang=lang)
    return {"match": match, "attachment": attachment}


class ReplayTimelinePayload(BaseModel):
    schema_version: int = Field(default=1, ge=1, le=2)
    extractor_status: str = Field(default="ok", max_length=32)
    equipped_consumables: list[str] = Field(default_factory=list, max_length=16)
    self_hp_curve: list[dict[str, Any]] = Field(default_factory=list, max_length=256)
    decode_intervals: list[dict[str, Any]] = Field(default_factory=list, max_length=64)
    verified_hits: list[dict[str, Any]] = Field(default_factory=list, max_length=64)
    dot_pressure: list[dict[str, Any]] = Field(default_factory=list, max_length=16)
    pursuit_direction: dict[str, Any] | None = None
    self_damage_buckets: list[dict[str, Any]] = Field(default_factory=list, max_length=64)


_SUMMARY_BG_TASKS: set[asyncio.Task[Any]] = set()


def _track_bg_task(coro: Any) -> asyncio.Task[Any]:
    task: asyncio.Task[Any] = asyncio.create_task(coro)
    _SUMMARY_BG_TASKS.add(task)

    def _done(t: asyncio.Task[Any]) -> None:
        _SUMMARY_BG_TASKS.discard(t)
        if not t.cancelled():
            exc = t.exception()
            if exc is not None:
                logger.warning("Background AI summary task failed: {}", exc)

    task.add_done_callback(_done)
    return task


def _resolve_replay_for_match(
    container: ApiContainer,
    match_doc: dict[str, Any],
) -> tuple[dict[str, Any] | None, str, int]:
    """Resolve replay strictly by verified arena_unique_id (never cross-attaching a rematch)."""
    rkey = match_roster_key(match_doc)
    arena_id = int((match_doc.get("coverage") or {}).get("replay_arena_unique_id") or 0)
    if arena_id <= 0:
        return None, rkey, 0
    replay_row = container.accounts.get_replay_results(rkey, arena_unique_id=arena_id)
    if replay_row is None:
        return None, rkey, arena_id
    return replay_row, rkey, int(replay_row.get("arena_unique_id") or arena_id)


def _find_authorized_subject(
    container: ApiContainer,
    account: AppAccount,
    match_doc: dict[str, Any],
    replay_row: dict[str, Any] | None,
    account_db_id: int,
) -> dict[str, Any]:
    """Allow summary access only for verified owner self / owner-team players."""
    realm = str(match_doc.get("realm") or "na")
    owner_ids = container.repo.list_exclusive_account_ids(account.binding_owner_id, realm)
    verified_teams: set[int] = set()
    if replay_row is not None and owner_ids:
        for rp in replay_row.get("players") or []:
            if int(rp.get("account_db_id") or 0) in owner_ids:
                verified_teams.add(int(rp.get("team_id") or 0))
    for p in match_doc.get("players") or []:
        if int(p.get("account_id") or 0) == int(account_db_id):
            if verified_teams and replay_row is not None:
                rp = next(
                    (r for r in (replay_row.get("players") or []) if int(r.get("account_db_id") or 0) == int(account_db_id)),
                    None,
                )
                if rp is not None and int(rp.get("team_id") or 0) in verified_teams:
                    return p
                raise HTTPException(status_code=403, detail="summary_restricted_to_owner_team")
            if p.get("is_self") or str(p.get("team") or "") == "friendly":
                return p
            raise HTTPException(status_code=403, detail="summary_restricted_to_owner_team")
    raise HTTPException(status_code=404, detail="player_not_in_match")


def _get_llm_service(container: ApiContainer) -> LLMSummaryService:
    if container.llm_summary is not None:
        return container.llm_summary
    s = container.settings
    return LLMSummaryService(
        enabled=s.llm_summary_enabled,
        base_url=s.llm_base_url,
        api_key=s.llm_api_key,
        model=s.llm_model,
        timeout_seconds=s.llm_timeout_seconds,
        max_concurrency=s.llm_max_concurrency,
        temperature=s.llm_temperature,
        reasoning_effort=s.llm_reasoning_effort,
        max_tokens=s.llm_max_tokens,
        job_deadline_seconds=s.llm_job_deadline_seconds,
    )


def _summary_battle_keys(match_doc: dict[str, Any], replay_row: dict[str, Any] | None) -> list[str]:
    """Canonical key now plus the pre-replay correlation key, so a review saved before the replay was
    attached is still found afterwards."""
    keys = [compute_battle_key(match_doc, replay_row)]
    if replay_row is not None:
        keys.append(compute_battle_key(match_doc, None))
    return keys


async def _stored_llm_summary(
    container: ApiContainer,
    llm_svc: LLMSummaryService,
    match_doc: dict[str, Any],
    replay_row: dict[str, Any] | None,
    subject_account_db_id: int,
    lang: str,
) -> dict[str, Any] | None:
    return await asyncio.to_thread(
        container.accounts.get_latest_llm_summary,
        deployment_scope=llm_svc.deployment_scope,
        battle_keys=_summary_battle_keys(match_doc, replay_row),
        subject_account_db_id=subject_account_db_id,
        lang=lang,
    )


async def _run_inprocess_summary_job(
    llm_svc: LLMSummaryService,
    payload: dict[str, Any],
    *,
    accounts_repo: Any,
    events: Any | None = None,
    max_attempts: int = 4,
) -> None:
    """Run an AI summary job in-process with bounded transient retries.

    Used when no local worker consumes `wows_ai_summary` (no honker queue, or an API-only staging
    replica sharing prod's DB/queue while running a newer prompt/schema version).
    """
    for attempt in range(1, max(1, max_attempts) + 1):
        action, delay = await llm_svc.run_queued_job(
            payload,
            accounts_repo=accounts_repo,
            events=events,
            attempt=attempt,
            max_attempts=max_attempts,
        )
        if action != "retry":
            return
        await asyncio.sleep(max(1, int(delay)))


async def _enqueue_summary_job(
    container: ApiContainer,
    llm_svc: LLMSummaryService,
    *,
    match_doc: dict[str, Any],
    replay_row: dict[str, Any] | None,
    battle_key: str,
    account_db_id: int,
    lang: str,
    input_revision: str,
    fact_sheet: dict[str, Any],
    profile: Any,
    force: bool = False,
    audit_account_id: str | None = None,
    audit_detail: dict[str, Any] | None = None,
) -> tuple[bool, dict[str, Any] | None]:
    """Claim the review row and enqueue its durable `wows_ai_summary` job atomically.

    The job survives restarts and the user leaving the page: a worker (on any replica) generates it and
    the next visit reads the saved review. Without a queue (no honker) or on an API-only staging
    replica sharing prod's queue, it runs in-process so prod's older worker never drops newer staging
    prompt versions and `radar.summary_ready` reaches staging's WebSocket clients.
    """
    request_token = uuid.uuid4().hex
    deadline_at = int(time.time()) + llm_svc.job_deadline_seconds
    payload = llm_svc.build_job_payload(
        battle_key=battle_key,
        subject_account_db_id=account_db_id,
        lang=lang,
        input_revision=input_revision,
        fact_sheet=fact_sheet,
        profile=profile,
        realm=str(match_doc.get("realm") or "na"),
        correlation_key=str(match_doc.get("correlation_key") or ""),
        request_token=request_token,
        deadline_at=deadline_at,
        forced=force,
    )
    run_in_process = (
        container.settings.wg_auth_origin == "staging" and not container.settings.workers_enabled
    )
    queue = None if run_in_process else container.repo.dbm.ai_summary_queue
    claimed, existing = await asyncio.to_thread(
        container.accounts.claim_and_enqueue_ai_summary_job,
        queue=queue,
        payload=payload,
        alias_battle_keys=_summary_battle_keys(match_doc, replay_row),
        **payload["key"],
        lease_token=request_token,
        lease_ttl_seconds=llm_svc.job_deadline_seconds,
        force=force,
        audit_account_id=audit_account_id,
        audit_detail=audit_detail,
    )
    if claimed and queue is None:
        _track_bg_task(
            _run_inprocess_summary_job(
                llm_svc, payload, accounts_repo=container.accounts, events=container.events
            )
        )
    return claimed, existing


async def _maybe_auto_generate_self_summary(
    container: ApiContainer,
    *,
    match_id: str,
    account: AppAccount,
    lang: str,
) -> None:
    """Automatically enqueue battle-scoped LLM summary for the uploader's own ship after replay attach."""
    if not container.settings.llm_auto_generate_self:
        return
    llm_svc = _get_llm_service(container)
    if not llm_svc.enabled or llm_svc.is_circuit_open():
        return
    try:
        match_doc = await asyncio.to_thread(container.accounts.get_live_match_for_owner, match_id, account.id)
        if match_doc is None:
            return
        self_player = next(
            (
                p
                for p in (match_doc.get("players") or [])
                if p.get("is_self") and p.get("post_status") == "exact" and p.get("account_id")
            ),
            None,
        )
        if self_player is None:
            return
        account_db_id = int(self_player["account_id"])
        replay_row, rkey, arena_id = await asyncio.to_thread(_resolve_replay_for_match, container, match_doc)
        timeline_row = (
            await asyncio.to_thread(
                container.accounts.get_replay_timeline,
                roster_key=rkey,
                arena_unique_id=arena_id,
                uploader_account_db_id=account_db_id,
            )
            if replay_row is not None
            else None
        )
        ships_meta = await asyncio.to_thread(container.repo.get_ships_map)
        fact_sheet, profile, _, input_revision = build_match_fact_sheet(
            match_doc=match_doc,
            player_view=self_player,
            replay_results=replay_row,
            timeline_row=timeline_row,
            ships_meta=ships_meta,
            lang=lang,
        )
        if fact_sheet["data_tier"] == "wg_api_diluted":
            return
        # Saved reviews are permanent: never auto-generate over one (only an admin regenerates).
        if await _stored_llm_summary(container, llm_svc, match_doc, replay_row, account_db_id, lang):
            return
        # The claim skips a ready / live-pending / cooling-down row (any alias key) on its own.
        await _enqueue_summary_job(
            container,
            llm_svc,
            match_doc=match_doc,
            replay_row=replay_row,
            battle_key=compute_battle_key(match_doc, replay_row),
            account_db_id=account_db_id,
            lang=lang,
            input_revision=input_revision,
            fact_sheet=fact_sheet,
            profile=profile,
        )
    except Exception as exc:
        logger.warning("Auto-trigger AI summary skipped for match {}: {}", match_id, exc)


@router.post("/matches/{match_id}/replay-timeline")
async def upload_replay_timeline(
    match_id: str,
    body: ReplayTimelinePayload,
    account: AppAccount = Depends(get_approved_account),
    container: ApiContainer = Depends(get_container),
) -> dict[str, Any]:
    """Separate, server-verified Tier B-lite / Tier B timeline upload bound strictly to uploader."""
    if not container.auth.rate_limiter.allow(f"replay_timeline:{account.id}", limit=30, window_seconds=3600):
        raise HTTPException(status_code=429, detail="replay_timeline_quota_exceeded")

    match_doc = await asyncio.to_thread(container.accounts.get_live_match_for_owner, match_id, account.id)
    if match_doc is None:
        raise HTTPException(status_code=404, detail="match_not_found")
    self_p = next((p for p in (match_doc.get("players") or []) if p.get("is_self")), None)
    if self_p is None or not self_p.get("account_id"):
        raise HTTPException(status_code=422, detail="self_player_missing")
    uploader_db_id = int(self_p["account_id"])
    realm = str(match_doc.get("realm") or "na")
    owner_ids = await asyncio.to_thread(container.repo.list_exclusive_account_ids, account.binding_owner_id, realm)
    if uploader_db_id not in owner_ids:
        raise HTTPException(status_code=403, detail="uploader_binding_required")

    replay_row, rkey, arena_id = await asyncio.to_thread(_resolve_replay_for_match, container, match_doc)
    if replay_row is None:
        raise HTTPException(status_code=409, detail="tier_a_replay_required_first")

    replay_player = next(
        (rp for rp in (replay_row.get("players") or []) if int(rp.get("account_db_id") or 0) == uploader_db_id),
        None,
    )
    if replay_player is None:
        raise HTTPException(status_code=422, detail="uploader_not_in_replay")

    derived, signal_flags = await asyncio.to_thread(
        validate_and_derive_timeline,
        body.model_dump(),
        player_row=replay_player,
        duration_sec=int(replay_row.get("duration_sec") or 0),
    )
    await asyncio.to_thread(
        container.accounts.upsert_replay_timeline,
        roster_key=rkey,
        arena_unique_id=arena_id,
        uploader_account_db_id=uploader_db_id,
        owner_account_id=account.id,
        timeline=derived,
        signal_flags=signal_flags,
    )
    return {"status": "accepted", "signal_flags": signal_flags}


@router.get("/matches/{match_id}/players/{account_db_id}/summary")
async def get_player_postgame_summary(
    match_id: str,
    account_db_id: int,
    lang: str | None = Query(default=None, pattern="^(zh|en)$"),
    account: AppAccount = Depends(get_approved_account),
    container: ApiContainer = Depends(get_container),
) -> dict[str, Any]:
    """Fetch battle-scoped cached AI summary (or instant Ship-Aware Deterministic Summary v2)."""
    match_doc = await asyncio.to_thread(container.accounts.get_live_match_for_owner, match_id, account.id)
    if match_doc is None:
        raise HTTPException(status_code=404, detail="match_not_found")
    replay_row, rkey, arena_id = await asyncio.to_thread(_resolve_replay_for_match, container, match_doc)
    subject_view = await asyncio.to_thread(_find_authorized_subject, container, account, match_doc, replay_row, account_db_id)
    eff_lang = lang or container.repo.resolve_language(
        user_id=account.binding_owner_id,
        fallback=container.settings.default_language,
    )

    timeline_row = (
        await asyncio.to_thread(
            container.accounts.get_replay_timeline,
            roster_key=rkey,
            arena_unique_id=arena_id,
            uploader_account_db_id=account_db_id,
        )
        if replay_row is not None
        else None
    )
    ships_meta = await asyncio.to_thread(container.repo.get_ships_map)
    fact_sheet, profile, verified_tags, input_revision = build_match_fact_sheet(
        match_doc=match_doc,
        player_view=subject_view,
        replay_results=replay_row,
        timeline_row=timeline_row,
        ships_meta=ships_meta,
        lang=eff_lang,
    )
    battle_key = compute_battle_key(match_doc, replay_row)
    llm_svc = _get_llm_service(container)
    now = int(time.time())

    hp_curve = (
        (timeline_row or {}).get("timeline", {}).get("self_hp_curve", [])
        if (timeline_row or {}).get("signal_flags", {}).get("hp_curve_valid")
        else []
    )
    stored = await _stored_llm_summary(container, llm_svc, match_doc, replay_row, account_db_id, eff_lang)
    if not llm_svc.enabled or fact_sheet["data_tier"] == "wg_api_diluted":
        if stored:
            return {
                "match_id": match_id,
                "battle_key": battle_key,
                "account_db_id": account_db_id,
                "lang": eff_lang,
                "data_tier": fact_sheet["data_tier"],
                "input_revision": input_revision,
                "status": "ready",
                "generator_kind": "llm",
                "model_id": stored["model_id"],
                "llm_enabled": llm_svc.enabled,
                "summary": stored["summary"],
                "stored": True,
                "regenerating": False,
                "verified_tags": verified_tags,
                "ship_profile": fact_sheet["ship_profile"],
                "evidence": fact_sheet["evidence"],
                "hp_curve": hp_curve,
            }
        return {
            "match_id": match_id,
            "battle_key": battle_key,
            "account_db_id": account_db_id,
            "lang": eff_lang,
            "data_tier": fact_sheet["data_tier"],
            "input_revision": input_revision,
            "status": "unavailable",
            "generator_kind": "none",
            "model_id": "",
            "llm_enabled": llm_svc.enabled,
            "summary": None,
            "verified_tags": verified_tags,
            "ship_profile": fact_sheet["ship_profile"],
            "evidence": fact_sheet["evidence"],
            "hp_curve": hp_curve,
        }

    model_id = llm_svc.model
    cached = await asyncio.to_thread(
        container.accounts.get_ai_summary,
        deployment_scope=llm_svc.deployment_scope,
        battle_key=battle_key,
        subject_account_db_id=account_db_id,
        lang=eff_lang,
        input_revision=input_revision,
        model_id=model_id,
        prompt_version=PROMPT_VERSION,
        schema_version=FACT_SHEET_SCHEMA_VERSION,
    )
    regenerating = False
    if (
        cached
        and cached.get("status") in ("ready", "pending")
        and cached.get("generator_kind") == "llm"
        and cached.get("summary")
    ):
        # A pending row that still carries an LLM summary is an admin regenerate in flight (or an
        # interrupted one): keep serving the previous review instead of hiding it.
        summary_out: dict[str, Any] | None = cached["summary"]
        gen_kind = "llm"
        cur_status = "ready"
        out_model_id = model_id
        regenerating = cached.get("status") == "pending" and int(cached.get("lease_expires_at") or 0) > now
    elif (
        cached
        and cached.get("status") == "failed_cooldown"
        and int(cached.get("lease_expires_at") or 0) > now
    ):
        summary_out = build_deterministic_summary_v2(fact_sheet, profile)
        gen_kind = "deterministic_v2"
        cur_status = "failed_cooldown"
        out_model_id = "deterministic_v2"
    elif (
        cached
        and cached.get("status") == "pending"
        and int(cached.get("lease_expires_at") or 0) > now
    ):
        summary_out = None
        gen_kind = "none"
        cur_status = "pending"
        out_model_id = model_id
    else:
        summary_out = None
        gen_kind = "none"
        cur_status = "unavailable"
        out_model_id = model_id

    if cur_status == "unavailable" or (cur_status == "ready" and not regenerating):
        # A job may be live under the other alias key (pre/post replay) or an older revision/prompt.
        active = await asyncio.to_thread(
            container.accounts.find_active_ai_summary_job,
            deployment_scope=llm_svc.deployment_scope,
            battle_keys=_summary_battle_keys(match_doc, replay_row),
            subject_account_db_id=account_db_id,
            lang=eff_lang,
        )
        if active is not None:
            if cur_status == "ready":
                regenerating = True
            else:
                cur_status = "pending"

    is_stored = False
    if cur_status != "ready" and stored:
        # A review saved for this battle under an older revision / prompt / model is served as-is.
        regenerating = cur_status == "pending"
        summary_out = stored["summary"]
        gen_kind = "llm"
        cur_status = "ready"
        out_model_id = stored["model_id"]
        is_stored = True

    return {
        "match_id": match_id,
        "battle_key": battle_key,
        "account_db_id": account_db_id,
        "lang": eff_lang,
        "data_tier": fact_sheet["data_tier"],
        "input_revision": input_revision,
        "status": cur_status,
        "generator_kind": gen_kind,
        "model_id": out_model_id,
        "llm_enabled": llm_svc.enabled,
        "summary": summary_out,
        "stored": is_stored,
        "regenerating": regenerating,
        "verified_tags": verified_tags,
        "ship_profile": fact_sheet["ship_profile"],
        "evidence": fact_sheet["evidence"],
        "hp_curve": hp_curve,
    }


@router.post("/matches/{match_id}/players/{account_db_id}/summary")
async def trigger_player_postgame_summary(
    match_id: str,
    account_db_id: int,
    response: Response,
    lang: str | None = Query(default=None, pattern="^(zh|en)$"),
    force: bool = Query(default=False),
    account: AppAccount = Depends(get_approved_account),
    container: ApiContainer = Depends(get_container),
) -> dict[str, Any]:
    """Trigger battle-scoped deduplicated AI summary generation (returns 200 if cached or 202 pending).

    `force=true` is admin-only: it regenerates even over a cached LLM summary (never over a live
    pending lease), with its own quota, and keeps the old summary if the regenerate fails.
    """
    if force:
        if not container.auth.is_effective_admin(account):
            raise HTTPException(status_code=403, detail="admin_required")
        if not container.auth.rate_limiter.allow(f"ai_summary_force:{account.id}", limit=60, window_seconds=3600):
            raise HTTPException(status_code=429, detail="ai_summary_force_quota_exceeded")
    elif not container.auth.rate_limiter.allow(f"ai_summary:{account.id}", limit=20, window_seconds=3600):
        raise HTTPException(status_code=429, detail="ai_summary_quota_exceeded")

    match_doc = await asyncio.to_thread(container.accounts.get_live_match_for_owner, match_id, account.id)
    if match_doc is None:
        raise HTTPException(status_code=404, detail="match_not_found")
    replay_row, rkey, arena_id = await asyncio.to_thread(_resolve_replay_for_match, container, match_doc)
    subject_view = await asyncio.to_thread(_find_authorized_subject, container, account, match_doc, replay_row, account_db_id)
    eff_lang = lang or container.repo.resolve_language(
        user_id=account.binding_owner_id,
        fallback=container.settings.default_language,
    )

    timeline_row = (
        await asyncio.to_thread(
            container.accounts.get_replay_timeline,
            roster_key=rkey,
            arena_unique_id=arena_id,
            uploader_account_db_id=account_db_id,
        )
        if replay_row is not None
        else None
    )
    ships_meta = await asyncio.to_thread(container.repo.get_ships_map)
    fact_sheet, profile, verified_tags, input_revision = build_match_fact_sheet(
        match_doc=match_doc,
        player_view=subject_view,
        replay_results=replay_row,
        timeline_row=timeline_row,
        ships_meta=ships_meta,
        lang=eff_lang,
    )
    battle_key = compute_battle_key(match_doc, replay_row)
    llm_svc = _get_llm_service(container)
    now = int(time.time())

    stored = None if force else await _stored_llm_summary(
        container, llm_svc, match_doc, replay_row, account_db_id, eff_lang
    )
    if stored:
        # Saved reviews are permanent: a normal request returns the saved one (only admins regenerate).
        return {
            "match_id": match_id,
            "battle_key": battle_key,
            "account_db_id": account_db_id,
            "lang": eff_lang,
            "data_tier": fact_sheet["data_tier"],
            "input_revision": input_revision,
            "status": "ready",
            "generator_kind": "llm",
            "model_id": stored["model_id"],
            "llm_enabled": llm_svc.enabled,
            "summary": stored["summary"],
            "stored": True,
            "regenerating": False,
            "verified_tags": verified_tags,
            "ship_profile": fact_sheet["ship_profile"],
            "evidence": fact_sheet["evidence"],
        }
    if not llm_svc.enabled or fact_sheet["data_tier"] == "wg_api_diluted":
        return {
            "match_id": match_id,
            "battle_key": battle_key,
            "account_db_id": account_db_id,
            "lang": eff_lang,
            "data_tier": fact_sheet["data_tier"],
            "input_revision": input_revision,
            "status": "unavailable",
            "generator_kind": "none",
            "model_id": "",
            "llm_enabled": llm_svc.enabled,
            "summary": None,
            "verified_tags": verified_tags,
            "ship_profile": fact_sheet["ship_profile"],
            "evidence": fact_sheet["evidence"],
        }

    model_id = llm_svc.model
    if force:
        base = {
            "match_id": match_id,
            "battle_key": battle_key,
            "account_db_id": account_db_id,
            "lang": eff_lang,
            "data_tier": fact_sheet["data_tier"],
            "input_revision": input_revision,
            "generator_kind": "none",
            "model_id": model_id,
            "llm_enabled": True,
            "summary": None,
            "verified_tags": verified_tags,
            "ship_profile": fact_sheet["ship_profile"],
            "evidence": fact_sheet["evidence"],
        }
        if llm_svc.is_circuit_open():
            return {**base, "status": "unavailable"}
        claimed, _existing = await _enqueue_summary_job(
            container,
            llm_svc,
            match_doc=match_doc,
            replay_row=replay_row,
            battle_key=battle_key,
            account_db_id=account_db_id,
            lang=eff_lang,
            input_revision=input_revision,
            fact_sheet=fact_sheet,
            profile=profile,
            force=True,
            audit_account_id=account.id,
            audit_detail={
                "match_id": match_id,
                "subject_account_db_id": account_db_id,
                "lang": eff_lang,
                "battle_key": battle_key,
            },
        )
        response.status_code = status.HTTP_202_ACCEPTED
        return {**base, "status": "pending", "regenerating": bool(claimed)}

    cached = await asyncio.to_thread(
        container.accounts.get_ai_summary,
        deployment_scope=llm_svc.deployment_scope,
        battle_key=battle_key,
        subject_account_db_id=account_db_id,
        lang=eff_lang,
        input_revision=input_revision,
        model_id=model_id,
        prompt_version=PROMPT_VERSION,
        schema_version=FACT_SHEET_SCHEMA_VERSION,
    )
    if (
        cached
        and cached.get("status") in ("ready", "pending")
        and cached.get("generator_kind") == "llm"
        and cached.get("summary")
    ):
        return {
            "regenerating": cached.get("status") == "pending" and int(cached.get("lease_expires_at") or 0) > now,
            "match_id": match_id,
            "battle_key": battle_key,
            "account_db_id": account_db_id,
            "lang": eff_lang,
            "data_tier": fact_sheet["data_tier"],
            "input_revision": input_revision,
            "status": "ready",
            "generator_kind": "llm",
            "model_id": model_id,
            "llm_enabled": True,
            "summary": cached["summary"],
            "verified_tags": verified_tags,
            "ship_profile": fact_sheet["ship_profile"],
            "evidence": fact_sheet["evidence"],
        }

    if (
        cached
        and cached.get("status") == "failed_cooldown"
        and int(cached.get("lease_expires_at") or 0) > now
    ):
        return {
            "match_id": match_id,
            "battle_key": battle_key,
            "account_db_id": account_db_id,
            "lang": eff_lang,
            "data_tier": fact_sheet["data_tier"],
            "input_revision": input_revision,
            "status": "failed_cooldown",
            "generator_kind": "deterministic_v2",
            "model_id": "deterministic_v2",
            "llm_enabled": True,
            "summary": build_deterministic_summary_v2(fact_sheet, profile),
            "verified_tags": verified_tags,
            "ship_profile": fact_sheet["ship_profile"],
            "evidence": fact_sheet["evidence"],
        }

    if llm_svc.is_circuit_open():
        return {
            "match_id": match_id,
            "battle_key": battle_key,
            "account_db_id": account_db_id,
            "lang": eff_lang,
            "data_tier": fact_sheet["data_tier"],
            "input_revision": input_revision,
            "status": "unavailable",
            "generator_kind": "none",
            "model_id": model_id,
            "llm_enabled": True,
            "summary": None,
            "verified_tags": verified_tags,
            "ship_profile": fact_sheet["ship_profile"],
            "evidence": fact_sheet["evidence"],
        }

    claimed, existing = await _enqueue_summary_job(
        container,
        llm_svc,
        match_doc=match_doc,
        replay_row=replay_row,
        battle_key=battle_key,
        account_db_id=account_db_id,
        lang=eff_lang,
        input_revision=input_revision,
        fact_sheet=fact_sheet,
        profile=profile,
    )
    if (
        not claimed
        and existing
        and existing.get("status") == "ready"
        and existing.get("generator_kind") == "llm"
        and existing.get("summary")
    ):
        # Lost a race with another client that just finished it.
        return {
            "match_id": match_id,
            "battle_key": battle_key,
            "account_db_id": account_db_id,
            "lang": eff_lang,
            "data_tier": fact_sheet["data_tier"],
            "input_revision": input_revision,
            "status": "ready",
            "generator_kind": "llm",
            "model_id": model_id,
            "llm_enabled": True,
            "summary": existing["summary"],
            "verified_tags": verified_tags,
            "ship_profile": fact_sheet["ship_profile"],
            "evidence": fact_sheet["evidence"],
        }
    if not claimed and existing and existing.get("status") == "failed_cooldown":
        # A concurrent delivery just failed and entered its cooldown.
        return {
            "match_id": match_id,
            "battle_key": battle_key,
            "account_db_id": account_db_id,
            "lang": eff_lang,
            "data_tier": fact_sheet["data_tier"],
            "input_revision": input_revision,
            "status": "failed_cooldown",
            "generator_kind": "deterministic_v2",
            "model_id": "deterministic_v2",
            "llm_enabled": True,
            "summary": build_deterministic_summary_v2(fact_sheet, profile),
            "verified_tags": verified_tags,
            "ship_profile": fact_sheet["ship_profile"],
            "evidence": fact_sheet["evidence"],
        }
    # Claimed, or another client/alias key already has a live job: either way it is pending.
    response.status_code = status.HTTP_202_ACCEPTED
    return {
        "match_id": match_id,
        "battle_key": battle_key,
        "account_db_id": account_db_id,
        "lang": eff_lang,
        "data_tier": fact_sheet["data_tier"],
        "input_revision": input_revision,
        "status": "pending",
        "generator_kind": "none",
        "model_id": model_id,
        "llm_enabled": True,
        "summary": None,
        "verified_tags": verified_tags,
        "ship_profile": fact_sheet["ship_profile"],
        "evidence": fact_sheet["evidence"],
    }
