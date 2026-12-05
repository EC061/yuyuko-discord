"""Economics breakdown, self-only exposure, v3 prompt gate, admin AI regenerate and rating v2 calibration."""

from __future__ import annotations

import asyncio
import copy
import dataclasses
import json
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx
from fastapi import HTTPException, Response

from wows_bot.db.accounts_repo import AccountsRepository
from wows_bot.db.repository import ShipMeta
from wows_bot.db.schema import DatabaseManager
from wows_bot.services.llm_prompts import POSTGAME_SUMMARY_JSON_SCHEMA, PROMPT_VERSION
from wows_bot.services.llm_summary import LLMSummaryService, validate_llm_summary
from wows_bot.services.postgame_analyzer import FACT_SHEET_SCHEMA_VERSION, build_match_fact_sheet
from wows_bot.services.pr import ExpectedShipValues
from wows_bot.services.radar import roster_has_carriers, serialize_player_for_client
from wows_bot.services.rating import rate_actual_match_v2
from wows_bot.services.replay_results import (
    BUNDLED_DIR,
    MAX_ECON_ITEMS,
    _private_earnings,
    merge_results,
)


def _constants() -> dict[str, Any]:
    return json.loads(sorted(BUNDLED_DIR.glob("*.json"))[-1].read_text())


def _raw_economics(
    *,
    premium_type: int = 2,
    credits_sub: dict[str, Any] | None = None,
    free_exp_enabled: bool = True,
) -> dict[str, Any]:
    """Shape copied from a real 15.10 replay (init/common/subtotal economics)."""
    c = _constants()
    pidx, iidx = c["PLAYER_PRIVATE_RESULTS_INDICES"], c["INIT_ECONOMICS_INDICES"]
    cidx, sidx = c["COMMON_ECONOMICS_INDICES"], c["SUBTOTAL_ECONOMICS_INDICES"]
    pdl: list[Any] = [None] * (max(pidx.values()) + 1)
    pdl[pidx["premium_type"]] = premium_type
    init = [0] * (max(iidx.values()) + 1)
    init[iidx["credits"]] = 224_774
    init[iidx["exp"]] = 1_828
    pdl[pidx["init_economics"]] = init
    com: list[Any] = [0] * (max(cidx.values()) + 1)
    com[cidx["auto_repair_list"]] = [["IDS_SSE_REPAIR_DISCOUNT", 0.0, True, 0], ["IDS_CLAN_SUPPLY_REPAIR_DISCOUNT", -0.1, True, 0]]
    com[cidx["auto_repair_credits"]] = 135_000
    com[cidx["auto_repair_factor"]] = 0.9
    com[cidx["auto_load_credits"]] = 25_180
    for k in ("ship_service_enabled", "credits_enabled", "exp_enabled"):
        com[cidx[k]] = True
    com[cidx["free_exp_enabled"]] = free_exp_enabled
    com[cidx["free_exp_factor"]] = 0.1
    com[cidx["premium_credits_factor"]] = 1.5
    com[cidx["premium_exp_factor"]] = 1.5
    com[cidx["wows_premium_credits_factor"]] = 1.5
    com[cidx["wows_premium_exp_factor"]] = 1.65
    pdl[pidx["common_economics"]] = com
    sub: list[Any] = [{"sse": [], "base": [], "mod": []} for _ in range(max(sidx.values()) + 1)]
    sub[sidx["free_exp"]] = {"sse": [], "base": [["FIRST_WIN", 0.5, True, 0], ["CLAN_SUPPLY_BONUS", 0.5, True, 0]], "mod": []}
    sub[sidx["ship_exp"]] = {"sse": [], "base": [["FIRST_WIN", 0.5, True, 0], ["CLAN_SUPPLY_BONUS", 0.03, True, 0]], "mod": []}
    sub[sidx["credits"]] = credits_sub or {"sse": [], "base": [], "mod": [["CAMO_BONUS", 0.2, True, 0]]}
    pdl[pidx["subtotal_economics"]] = sub
    return {"privateDataList": pdl}


def test_breakdown_reconciles_with_totals() -> None:
    out = _private_earnings(_raw_economics(), _constants())
    bd = out["breakdown"]
    cr = bd["credits"]
    assert bd["premium_type"] == 2
    bonus = sum(b["amount"] for b in cr["bonuses"])
    assert cr["base"] + cr["premium_amount"] + bonus - sum(cr["costs"].values()) == cr["net"] == out["credits"]
    assert cr["costs"]["repair"] == 135_000  # #79 semantics: deducted as reported
    assert cr["repair_discounts"] == [{"source": "IDS_CLAN_SUPPLY_REPAIR_DISCOUNT", "factor": -0.1}]
    xp = bd["xp"]
    assert xp["base"] == 1_828 and xp["premium_factor"] == 1.65
    assert xp["base"] + xp["premium_amount"] + sum(b["amount"] for b in xp["bonuses"]) == xp["total"] == out["xp"]
    assert [b["source"] for b in xp["bonuses"]] == ["FIRST_WIN", "CLAN_SUPPLY_BONUS"]
    fx = bd["free_xp"]
    # round(1828 * 1.65) = 3016 → *0.1 = 302; +50% (151) +50% (151)
    assert fx["base"] == 302 and fx["total"] == out["free_xp"] == 604


def test_breakdown_sanitizes_and_caps_client_sources() -> None:
    items = [[f"BOOST_{i}", 0.01, True, 0] for i in range(MAX_ECON_ITEMS + 5)]
    items.append(["<script>", 0.5, True, 0])
    items.append(["x" * 200, 0.5, True, 0])
    raw = _raw_economics(credits_sub={"sse": [], "base": [], "mod": items})
    uncapped = _private_earnings(_raw_economics(credits_sub={"sse": [], "base": [], "mod": items[:3]}), _constants())
    out = _private_earnings(raw, _constants())
    rows = out["breakdown"]["credits"]["bonuses"]
    assert len(rows) == MAX_ECON_ITEMS
    assert rows[-1]["source"] == "OTHER"
    cr = out["breakdown"]["credits"]
    assert cr["base"] + cr["premium_amount"] + sum(r["amount"] for r in rows) - sum(cr["costs"].values()) == out["credits"]
    assert all(r["source"].replace("_", "").isalnum() for r in rows)
    assert uncapped["breakdown"]["credits"]["bonuses"][0]["source"] == "BOOST_0"


def test_free_xp_disabled_is_zero_not_missing() -> None:
    out = _private_earnings(_raw_economics(free_exp_enabled=False), _constants())
    assert out["free_xp"] == 0 and out["breakdown"]["free_xp"]["enabled"] is False


def test_merge_keeps_each_breakdown_with_its_total() -> None:
    full = _private_earnings(_raw_economics(), _constants())
    sparse = {"credits": 999, "xp": None, "breakdown": {"premium_type": 0, "credits": {"net": 999}}}
    base = {"uploader_account_db_id": 1, "players": [], "private": {"1": full}}
    inc = {**copy.deepcopy(base), "private": {"1": sparse}}
    merged = merge_results(merge_results(None, base), inc)
    p = merged["private"]["1"]
    assert p["credits"] == 999 and p["breakdown"]["credits"] == {"net": 999}
    assert p["xp"] == full["xp"] and p["breakdown"]["xp"] == full["breakdown"]["xp"]
    assert p["free_xp"] == full["free_xp"] and p["breakdown"]["free_xp"] == full["breakdown"]["free_xp"]


def test_serializer_keeps_breakdown_on_self_row_only() -> None:
    detail = {"earned_breakdown": {"premium_type": 2}, "earned_free_xp": 604, "earned_xp": 1, "earned_credits": 2}
    me = serialize_player_for_client({"team": "friendly", "is_self": True, **detail})
    mate = serialize_player_for_client({"team": "friendly", "is_self": False, **detail})
    enemy = serialize_player_for_client({"team": "enemy", "is_self": False, **detail})
    assert me["earned_breakdown"] and me["earned_free_xp"] == 604
    assert "earned_breakdown" not in mate and "earned_free_xp" not in mate and mate["earned_xp"] == 1
    assert not {"earned_breakdown", "earned_free_xp", "earned_xp", "earned_credits"} & set(enemy)


# ---------------------------------------------------------------- v3 prompt / grounding gate


def _fs() -> dict[str, Any]:
    return {
        "data_tier": "wg_api_exact",
        "lang": "zh",
        "subject": {"rating_0_10": 6.0},
        "ship_profile": {"anti_capabilities": [], "unknown_slots": []},
        "evidence": [{"id": "E1", "kind": "wg_api_totals", "damage": 139000, "frags": 5}],
    }


def _reply(**kw: Any) -> dict[str, Any]:
    base = {
        "headline": "一个人把对面送回港口",
        "summary": "队友前期崩得稀碎，你一个人拿了 5 杀硬是把局翻了过来。建议直接立个铜像。",
        "claims": [{"text": "打出13.9万伤害、5击杀", "fact_refs": ["E1"]}],
        "role_fit": {"verdict": "exemplary", "note": "这才叫开船"},
        "tone": "positive",
    }
    base.update(kw)
    return base


def test_v3_schema_drops_coaching_tip_and_bumps_version() -> None:
    assert PROMPT_VERSION.startswith("v3")
    assert "coaching_tip" not in POSTGAME_SUMMARY_JSON_SCHEMA["properties"]
    # Title + body only: no role verdict line requested or returned (legacy replies with it still validate).
    assert "role_fit" not in POSTGAME_SUMMARY_JSON_SCHEMA["properties"]
    assert POSTGAME_SUMMARY_JSON_SCHEMA["required"] == ["headline", "summary", "claims", "tone"]
    out, reasons = validate_llm_summary(_reply(), _fs())
    assert reasons == [] and out is not None and "coaching_tip" not in out and "role_fit" not in out
    bare = {k: v for k, v in _reply().items() if k != "role_fit"}
    out2, reasons2 = validate_llm_summary(bare, _fs())
    assert reasons2 == [] and set(out2) == {"headline", "summary", "claims", "tone"}


def test_gate_rejects_stat_dumps_but_allows_story_numbers_and_hull_names() -> None:
    dump = _reply(summary="这把你轰出13.9万输出，扛下10.4万伤害还回血4.2万，最后被收走。")
    _, reasons = validate_llm_summary(dump, _fs())
    assert "summary_stat_dump" in reasons
    hl = _reply(headline="吾妻打出13.9万输出")
    _, reasons = validate_llm_summary(hl, _fs())
    assert "headline_stat" in reasons
    for dumpy in (
        "You went off: 5 kills, 4 fires and the enemy just melted.",
        "这把你5击杀、4点火，对面直接崩了。",
        "这把你 AP100k, HE90k 把对面打穿了。",
        "这把你拿了五杀还点了三次火。",
        "This was wild — five kills and three citadels before the cap fell.",
    ):
        _, reasons = validate_llm_summary(_reply(summary=dumpy), _fs())
        assert "summary_stat_dump" in reasons, dumpy
    _, reasons = validate_llm_summary(_reply(headline="5 kills and a dream"), _fs())
    assert "headline_stat" in reasons
    for story in (
        "你开 U-2501 硬是在 1v3 里守住了点，对面直接崩了。",
        "队友前期崩得稀碎，你一个人拿了 5 杀硬是把局翻了过来。",
        "You held the cap 1v3 in your U-2501 and they just folded.",
        "一发鱼雷把对面送走，一个人扛住了整条线。",
    ):
        out, reasons = validate_llm_summary(_reply(summary=story), _fs())
        assert reasons == [] and out is not None, (story, reasons)


# ---------------------------------------------------------------- admin forced regenerate


def _llm_ok(headline: str) -> httpx.Response:
    reply = _reply(headline=headline)
    return httpx.Response(
        200, json={"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(reply, ensure_ascii=False)}}]}
    )


def _key(svc: LLMSummaryService) -> dict[str, Any]:
    return {
        "deployment_scope": "prod", "battle_key": "bk", "subject_account_db_id": 1001, "lang": "zh",
        "input_revision": "rev", "model_id": svc.model, "prompt_version": PROMPT_VERSION,
        "schema_version": FACT_SHEET_SCHEMA_VERSION,
    }


@pytest.mark.asyncio
async def test_forced_claim_reclaims_ready_restores_on_failure_and_audits(tmp_path: Path) -> None:
    dbm = DatabaseManager(tmp_path / "f.db").open()
    try:
        accounts = AccountsRepository(dbm)
        admin = accounts.create_email_account(
            email="a@example.com", password_hash="h", display_name="A", is_approved=True, email_verified=True
        )
        svc = LLMSummaryService(enabled=True, base_url="https://llm.test/v1", api_key="k", model="qwen3.8-flash-next")
        k = _key(svc)
        assert accounts.claim_ai_summary_job(**k, lease_token="t1")[0]
        assert accounts.publish_ai_summary(**k, lease_token="t1", generator_kind="llm", summary=_reply(headline="旧的"))

        # Ordinary claim never reclaims a ready LLM row; forced one does and keeps the old summary.
        assert not accounts.claim_ai_summary_job(**k, lease_token="t2")[0]
        ok, _ = accounts.claim_ai_summary_job(
            **k, lease_token="t3", force=True, audit_account_id=admin.id, audit_detail={"match_id": "m"}
        )
        assert ok
        # A second forced claim cannot steal the live lease.
        assert not accounts.claim_ai_summary_job(**k, lease_token="t4", force=True)[0]
        logs = accounts.list_audit_logs(limit=10, offset=0)
        assert any(log["action"] == "ai_summary_regenerated" for log in logs)

        ship = ShipMeta(
            ship_id=1, name_en="Yamato", name_zh="大和", tier=10, ship_type="Battleship", nation="japan",
            is_premium=False, is_special=False, icon_small="", icon_medium="", icon_large="",
        )
        fs, profile, _, _ = build_match_fact_sheet(
            match_doc={"id": "m", "realm": "na", "correlation_key": "c", "match_group": "pvp", "outcome": "win"},
            player_view={"account_id": 1001, "ship_id": 1, "is_self": True, "actual_rating": 6.0,
                         "actual_damage": 139_000, "actual_frags": 5, "post_status": "exact"},
            replay_results=None, timeline_row=None, ships_meta={1: ship}, lang="zh",
        )
        with respx.mock:
            respx.post("https://llm.test/v1/chat/completions").mock(return_value=httpx.Response(503))
            res = await svc.generate_and_cache(
                accounts_repo=accounts, battle_key="bk", subject_account_db_id=1001, fact_sheet=fs,
                profile=profile, input_revision="rev", forced_lease_token="t3",
            )
        assert res["status"] == "restored"
        row = accounts.get_ai_summary(**k)
        assert row["status"] == "ready" and row["summary"]["headline"] == "旧的"

        ok, _ = accounts.claim_ai_summary_job(**k, lease_token="t5", force=True)
        assert ok
        with respx.mock:
            respx.post("https://llm.test/v1/chat/completions").mock(return_value=_llm_ok("新的锐评来了"))
            res = await svc.generate_and_cache(
                accounts_repo=accounts, battle_key="bk", subject_account_db_id=1001, fact_sheet=fs,
                profile=profile, input_revision="rev", forced_lease_token="t5",
            )
        assert res["status"] == "ready"
        assert accounts.get_ai_summary(**k)["summary"]["headline"] == "新的锐评来了"
        await svc.aclose()
    finally:
        dbm.close()


@pytest.mark.asyncio
async def test_force_route_is_admin_only(tmp_path: Path) -> None:
    from wows_bot.api.app import ApiContainer
    from wows_bot.api.routes_radar import _SUMMARY_BG_TASKS, trigger_player_postgame_summary
    from wows_bot.clients.wg_api import WGApiClient
    from wows_bot.clients.yuyuko_rank import YuyukoRankClient
    from wows_bot.config import Settings
    from wows_bot.db.repository import Repository
    from wows_bot.services.auth import AuthService
    from wows_bot.services.events import EventBus
    from wows_bot.services.mailer import MailerService
    from wows_bot.services.queries import QueryService
    from wows_bot.services.radar import RadarService

    dbm = DatabaseManager(tmp_path / "r.db").open()
    try:
        repo = Repository(dbm)
        accounts = AccountsRepository(dbm)
        settings = Settings(
            db_path=tmp_path / "r.db", data_dir=tmp_path, jwt_secret="x" * 40, api_enabled=True,
            discord_enabled=False, workers_enabled=False, llm_summary_enabled=True, admin_user_ids="777000111",
        )
        svc = LLMSummaryService(enabled=True, base_url="https://llm.test/v1", api_key="k", model="qwen3.8-flash-next")
        acc = accounts.create_email_account(
            email="o@example.com", password_hash="h", display_name="O", is_approved=True, email_verified=True
        )
        accounts.save_live_match(
            {
                "id": "m1", "owner_account_id": acc.id, "ingest_idempotency_key": "i1", "correlation_key": "c1",
                "realm": "na", "map_name": "North", "map_display_name": "North", "match_group": "pvp",
                "game_logic": "Domination", "started_at": 1_700_000_000, "ended_at": 1_700_000_600,
                "deadline_at": 1_700_001_860, "status": "completed", "outcome": "win", "rating_model_version": "v2",
                "summary": {}, "coverage": {}, "created_at": 1_700_000_000, "updated_at": 1_700_000_600,
                "players": [{
                    "account_id": 1001, "nickname": "O", "team": "friendly", "is_self": True, "ship_id": 1,
                    "ship_name_en": "Yamato", "ship_name_zh": "大和", "ship_tier": 10, "ship_type": "Battleship",
                    "post_status": "exact", "actual_rating": 6.0, "actual_damage": 120_000, "actual_frags": 1,
                }],
            }
        )
        events = EventBus()
        wg = WGApiClient("k", rate_per_sec=500.0)
        container = ApiContainer(
            settings=settings, repo=repo, accounts=accounts,
            auth=AuthService(settings, accounts, MailerService(settings, send_hook=None)),
            queries=QueryService(repo, wg, YuyukoRankClient("https://example.invalid", enabled=False)),
            radar=RadarService(repo, accounts, wg, events, constants_cache_dir=tmp_path / "c"),
            events=events, llm_summary=svc,
        )
        with pytest.raises(HTTPException) as ei:
            await trigger_player_postgame_summary(
                "m1", 1001, Response(), lang="zh", force=True, account=acc, container=container
            )
        assert ei.value.status_code == 403 and ei.value.detail == "admin_required"

        admin = dataclasses.replace(acc, discord_user_id="777000111")
        with respx.mock:
            respx.post("https://llm.test/v1/chat/completions").mock(return_value=_llm_ok("管理员重生成"))
            resp = Response()
            body = await trigger_player_postgame_summary(
                "m1", 1001, resp, lang="zh", force=True, account=admin, container=container
            )
            assert resp.status_code == 202 and body["status"] == "pending" and body["regenerating"] is True
            if _SUMMARY_BG_TASKS:
                await asyncio.gather(*list(_SUMMARY_BG_TASKS))
        logs = accounts.list_audit_logs(limit=10, offset=0)
        entry = next(log for log in logs if log["action"] == "ai_summary_regenerated")
        assert entry["detail"]["match_id"] == "m1" and entry["detail"]["subject_account_db_id"] == 1001
        await svc.aclose()
    finally:
        dbm.close()


# ---------------------------------------------------------------- rating v2 calibration


def _monmouth(**kw: Any) -> dict[str, Any]:
    exp = {1: ExpectedShipValues(ship_id=1, average_damage=86_700, average_frags=0.8, win_rate=50.0)}
    args: dict[str, Any] = dict(
        ship_id=1, tier=10, ship_type="Cruiser", battles_delta=1, wins_delta=1, damage_delta=114_452, frags_delta=0,
        spotting_delta=13_705, potential_delta=142_200, planes_delta=0, attribution_status="exact",
        predicted_rating=None, expected_map=exp, ships_meta={}, post_source="wg_api", survived=False,
        capture_points=0, dropped_capture_points=0,
    )
    args.update(kw)
    return rate_actual_match_v2(**args)


def test_strong_damage_win_without_kills_is_not_below_average() -> None:
    r = _monmouth()
    assert r["actual_rating"] >= 5.0
    assert r["actual_impact_pr"] >= 1100


def test_carrier_flag_controls_anti_air_factor() -> None:
    no_cv = _monmouth(match_has_carriers=False)
    assert "A" not in {f["key"] for f in no_cv["breakdown"]["factors"]}
    assert abs(sum(f["weight"] for f in no_cv["breakdown"]["factors"]) - 1.0) < 1e-3
    with_cv = _monmouth(match_has_carriers=True)
    unknown = _monmouth(match_has_carriers=None)
    # Zero planes in a carrier match counts against you; with an unknown roster it never does.
    assert with_cv["actual_rating"] < unknown["actual_rating"]
    a_unknown = next(f for f in unknown["breakdown"]["factors"] if f["key"] == "A")
    assert a_unknown["ratio"] == 1.0


def test_roster_has_carriers() -> None:
    assert roster_has_carriers(["Cruiser", "AirCarrier"]) is True
    assert roster_has_carriers(["Cruiser", "Destroyer"]) is False
    assert roster_has_carriers(["Cruiser", None]) is None
    assert roster_has_carriers([]) is None


@pytest.mark.parametrize(
    ("outcome", "rating", "must_not"),
    [("win", 8.5, "carry"), ("draw", 8.5, "except win"), ("unknown", 2.0, "白给")],
)
def test_deterministic_fallback_never_invents_a_story(outcome: str, rating: float, must_not: str) -> None:
    from wows_bot.services.postgame_analyzer import build_deterministic_summary_v2

    ship = ShipMeta(
        ship_id=1, name_en="Yamato", name_zh="大和", tier=10, ship_type="Battleship", nation="japan",
        is_premium=False, is_special=False, icon_small="", icon_medium="", icon_large="",
    )
    for lang in ("zh", "en"):
        fs, profile, _, _ = build_match_fact_sheet(
            match_doc={"id": "m", "realm": "na", "correlation_key": "c", "match_group": "pvp", "outcome": outcome},
            player_view={"account_id": 1, "ship_id": 1, "is_self": True, "actual_rating": rating,
                         "actual_damage": 50_000, "actual_frags": 0, "post_status": "exact"},
            replay_results=None, timeline_row=None, ships_meta={1: ship}, lang=lang,
        )
        out = build_deterministic_summary_v2(fs, profile)
        text = (out["headline"] + out["summary"]).lower()
        assert must_not.lower() not in text
        assert "solo" not in text and "一个人" not in text
        assert "coaching_tip" not in out


def _rows_total(section: dict[str, Any], kind: str) -> int:
    bonus = sum(b["amount"] for b in section["bonuses"])
    if kind == "credits":
        return (section["base"] - section["penalty"] + section["compensation"] + section["premium_amount"] + bonus
                - sum(section["costs"].values()) + section["adjustment"])
    if kind == "xp":
        return section["base"] - section["penalty"] + section["premium_amount"] + bonus + section["adjustment"]
    return section["base"] + bonus + section["adjustment"]


def test_rows_reconcile_with_disabled_earnings_penalty_floor_and_clamps() -> None:
    c = _constants()
    cidx, iidx, pidx = c["COMMON_ECONOMICS_INDICES"], c["INIT_ECONOMICS_INDICES"], c["PLAYER_PRIVATE_RESULTS_INDICES"]
    raw = _raw_economics()
    raw["privateDataList"][pidx["common_economics"]][cidx["exp_enabled"]] = False
    raw["privateDataList"][pidx["init_economics"]][iidx["credits_penalty"]] = 224_781  # 7 above base
    out = _private_earnings(raw, c)
    bd = out["breakdown"]
    assert out["xp"] == 0 and _rows_total(bd["xp"], "xp") == 0
    assert bd["credits"]["penalty"] == 224_774  # floored at base
    assert _rows_total(bd["credits"], "credits") == out["credits"]
    assert _rows_total(bd["free_xp"], "free") == out["free_xp"]
    assert bd["credits"]["premium_type"] == 2 and bd["xp"]["premium_type"] == 2


@pytest.mark.asyncio
async def test_interrupted_forced_regenerate_never_loses_the_previous_summary(tmp_path: Path) -> None:
    dbm = DatabaseManager(tmp_path / "i.db").open()
    try:
        accounts = AccountsRepository(dbm)
        svc = LLMSummaryService(enabled=True, base_url="https://llm.test/v1", api_key="k", model="qwen3.8-flash-next")
        k = _key(svc)
        assert accounts.claim_ai_summary_job(**k, lease_token="t1")[0]
        assert accounts.publish_ai_summary(**k, lease_token="t1", generator_kind="llm", summary=_reply(headline="旧的"))
        # Worker claims a forced run and then dies (lease expires without restore).
        assert accounts.claim_ai_summary_job(**k, lease_token="t2", force=True, lease_ttl_seconds=15)[0]
        row = accounts.get_ai_summary(**k)
        assert row["status"] == "pending" and row["summary"]["headline"] == "旧的"
        # Release from a skipped run never deletes a row that still carries an LLM summary.
        assert accounts.release_ai_summary_lease(**k, lease_token="t2") is False
        assert accounts.get_ai_summary(**k) is not None
        with accounts.db.transaction() as tx:
            tx.execute("UPDATE match_ai_summaries SET lease_expires_at = 1")
        # An ordinary claim after expiry recovers the kept review as ready instead of regenerating.
        claimed, existing = accounts.claim_ai_summary_job(**k, lease_token="t3")
        assert not claimed and existing["status"] == "ready" and existing["summary"]["headline"] == "旧的"
        assert accounts.get_ai_summary(**k)["status"] == "ready"

        # Stale workers: release/cooldown with a lost lease report False (so no events are published).
        assert accounts.fail_ai_summary_cooldown(**k, lease_token="nope") is False
        assert accounts.renew_ai_summary_lease(**k, lease_token="nope", lease_ttl_seconds=60) is False
        await svc.aclose()
    finally:
        dbm.close()


def test_roster_with_known_carrier_and_unknown_class_is_true() -> None:
    assert roster_has_carriers(["AirCarrier", None]) is True


def test_gate_edge_cases_from_recheck() -> None:
    from wows_bot.services.llm_summary import _count_quantities, _extract_claim_large_quantities

    assert _extract_claim_large_quantities("Dealt 50,000, then left the flank") == [50000.0]
    assert _extract_claim_large_quantities("打出9,999.5万伤害") == [99_995_000.0]
    assert _count_quantities("你开U-2501稳住了") == 0
    assert _count_quantities("三番五次被点名，还是活下来了") == 0
    assert _count_quantities("你一个人收了两条战列") == 1
    assert _count_quantities("one kill and one citadel") == 2


@pytest.mark.asyncio
async def test_expired_forced_lease_is_not_revived(tmp_path: Path) -> None:
    dbm = DatabaseManager(tmp_path / "e.db").open()
    try:
        accounts = AccountsRepository(dbm)
        svc = LLMSummaryService(enabled=True, base_url="https://llm.test/v1", api_key="k", model="qwen3.8-flash-next")
        k = _key(svc)
        assert accounts.claim_ai_summary_job(**k, lease_token="t1", force=True)[0]
        assert accounts.renew_ai_summary_lease(**k, lease_token="t1", lease_ttl_seconds=60) is True
        with accounts.db.transaction() as tx:
            tx.execute("UPDATE match_ai_summaries SET lease_expires_at = 1")
        assert accounts.renew_ai_summary_lease(**k, lease_token="t1", lease_ttl_seconds=60) is False
        await svc.aclose()
    finally:
        dbm.close()


# ---------------------------------------------------------------- objectives with no lobby captures


def test_lobby_objective_zero_requires_trustworthy_telemetry() -> None:
    from wows_bot.services.rating import lobby_objective_zero

    zero = {"cp_capture_points": 0.0, "cp_dropped_points": 0.0, "capture_points": 0, "dropped_capture_points": 0}
    assert lobby_objective_zero([]) is None
    assert lobby_objective_zero([zero, zero]) is True
    # Legacy-only rows synthesise 0 when the build omits the field: unknown, not proven zero.
    assert lobby_objective_zero([zero, {"capture_points": 0, "dropped_capture_points": 0}]) is None
    # Any positive observation anywhere (including AFK rows or partial telemetry) wins.
    assert lobby_objective_zero([zero, {"capture_points": 5, "is_afk": True}]) is False
    assert lobby_objective_zero([zero, {**zero, "cp_dropped_points": 12.0}]) is False


def test_objective_factor_neutral_when_nobody_captured() -> None:
    def obj(r: dict[str, Any]) -> dict[str, Any] | None:
        return next((f for f in r["breakdown"]["factors"] if f["key"] == "O"), None)

    kw: dict[str, Any] = dict(ship_type="Destroyer", wins_delta=0, damage_delta=30_000, spotting_delta=20_000)
    plain = _monmouth(**kw)
    assert obj(plain)["ratio"] == 0.0 and "neutral_reason" not in obj(plain)
    neutral = _monmouth(**kw, match_xp_context={"lobby_objective_zero": True})
    assert obj(neutral)["ratio"] == 1.0 and obj(neutral)["neutral_reason"] == "no_lobby_objectives"
    assert neutral["actual_rating"] > plain["actual_rating"]
    # Unknown telemetry keeps the observed zero.
    assert obj(_monmouth(**kw, match_xp_context={"lobby_objective_zero": None}))["ratio"] == 0.0

    # Tier A (replay-verified) path as well.
    ctx = {"lobby_median_raw_xp": 1500.0, "valid_xp_count": 20, "lobby_objective_zero": True}
    tier_a = _monmouth(**kw, post_source="replay", raw_xp=1500, duration_sec=900, life_time_sec=600,
                       match_xp_context=ctx)
    assert tier_a["signal_tier"] == "replay_verified" and obj(tier_a)["ratio"] == 1.0
