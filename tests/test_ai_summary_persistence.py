"""Saved LLM reviews are permanent: any later visit shows them; only an admin regenerates."""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx
from ai_queue_helpers import drain_ai_queue
from fastapi import Response

from wows_bot.db.accounts_repo import AccountsRepository
from wows_bot.db.schema import DatabaseManager
from wows_bot.services.llm_summary import LLMSummaryService

OLD = {"headline": "旧的锐评", "summary": "这把你烤了一整局，最后还是赢了。", "claims": [], "tone": "positive"}


def _container(tmp_path: Path, *, llm_enabled: bool = True) -> tuple[Any, Any, Any, Any]:
    from wows_bot.api.app import ApiContainer
    from wows_bot.clients.wg_api import WGApiClient
    from wows_bot.clients.yuyuko_rank import YuyukoRankClient
    from wows_bot.config import Settings
    from wows_bot.db.repository import Repository
    from wows_bot.services.auth import AuthService
    from wows_bot.services.events import EventBus
    from wows_bot.services.mailer import MailerService
    from wows_bot.services.queries import QueryService
    from wows_bot.services.radar import RadarService

    dbm = DatabaseManager(tmp_path / "p.db").open()
    repo = Repository(dbm)
    accounts = AccountsRepository(dbm)
    settings = Settings(
        db_path=tmp_path / "p.db", data_dir=tmp_path, jwt_secret="x" * 40, api_enabled=True,
        discord_enabled=False, workers_enabled=False, llm_summary_enabled=llm_enabled, admin_user_ids="777000111",
        llm_auto_generate_self=True,
    )
    svc = LLMSummaryService(enabled=llm_enabled, base_url="https://llm.test/v1", api_key="k", model="qwen3.8-flash-next")
    acc = accounts.create_email_account(email="o@example.com", password_hash="h", display_name="O", is_approved=True,
                                        email_verified=True)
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
    return container, dbm, svc, acc


def _save_old(accounts: AccountsRepository, *, battle_key: str = "corr:na:c1", prompt: str = "v2.1",
              model: str = "older-model", updated: int = 1_700_000_700) -> None:
    with accounts.db.transaction() as tx:
        tx.execute(
            """INSERT INTO match_ai_summaries (deployment_scope, battle_key, subject_account_db_id, lang,
               input_revision, model_id, prompt_version, schema_version, status, generator_kind, summary_json,
               created_at, updated_at) VALUES ('prod', ?, 1001, 'zh', 'old-rev', ?, ?, 1, 'ready', 'llm', ?, ?, ?)""",
            [battle_key, model, prompt, json.dumps(OLD, ensure_ascii=False), updated, updated],
        )


@pytest.mark.asyncio
async def test_saved_review_is_served_forever_and_never_regenerated_for_users(tmp_path: Path) -> None:
    from wows_bot.api.routes_radar import (
        get_player_postgame_summary,
        trigger_player_postgame_summary,
    )

    container, dbm, svc, acc = _container(tmp_path)
    try:
        _save_old(container.accounts)
        got = await get_player_postgame_summary("m1", 1001, lang="zh", account=acc, container=container)
        assert got["status"] == "ready" and got["generator_kind"] == "llm" and got["stored"] is True
        assert got["summary"]["headline"] == "旧的锐评" and got["model_id"] == "older-model"

        with respx.mock(assert_all_called=False) as router:
            llm = router.post("https://llm.test/v1/chat/completions").mock(return_value=httpx.Response(500))
            resp = Response()
            posted = await trigger_player_postgame_summary("m1", 1001, resp, lang="zh", force=False, account=acc,
                                                           container=container)
            assert posted["status"] == "ready" and posted["summary"]["headline"] == "旧的锐评"
            assert resp.status_code != 202 and not llm.called
        await svc.aclose()
    finally:
        dbm.close()


@pytest.mark.asyncio
async def test_saved_review_survives_disabled_llm_and_replay_attach_key_change(tmp_path: Path) -> None:
    from wows_bot.api.routes_radar import _summary_battle_keys, get_player_postgame_summary

    container, dbm, svc, acc = _container(tmp_path, llm_enabled=False)
    try:
        _save_old(container.accounts)
        got = await get_player_postgame_summary("m1", 1001, lang="zh", account=acc, container=container)
        assert got["status"] == "ready" and got["summary"]["headline"] == "旧的锐评"
        doc = container.accounts.get_live_match_for_owner("m1", acc.id)
        keys = _summary_battle_keys(doc, {"arena_unique_id": 5, "players": [{"name": "O", "ship_id": 1}]})
        assert keys[0].startswith("arena:") and keys[1] == "corr:na:c1"
        assert container.accounts.get_latest_llm_summary(
            deployment_scope="prod", battle_keys=keys, subject_account_db_id=1001, lang="zh"
        )["summary"]["headline"] == "旧的锐评"
        await svc.aclose()
    finally:
        dbm.close()


@pytest.mark.asyncio
async def test_admin_regenerate_replaces_the_saved_review(tmp_path: Path) -> None:
    from wows_bot.api.routes_radar import (
        get_player_postgame_summary,
        trigger_player_postgame_summary,
    )

    container, dbm, svc, acc = _container(tmp_path)
    try:
        _save_old(container.accounts)
        admin = dataclasses.replace(acc, discord_user_id="777000111")
        new = {"headline": "一个人送走对面", "summary": "这把你一个人把对面送回港口。", "tone": "positive",
               "claims": [{"text": "打出12万伤害", "fact_refs": ["E1"]}]}
        with respx.mock:
            respx.post("https://llm.test/v1/chat/completions").mock(
                return_value=httpx.Response(200, json={"choices": [{"finish_reason": "stop", "message": {
                    "content": json.dumps(new, ensure_ascii=False)}}]})
            )
            resp = Response()
            body = await trigger_player_postgame_summary("m1", 1001, resp, lang="zh", force=True, account=admin,
                                                         container=container)
            assert resp.status_code == 202 and body["regenerating"] is True
            # The old review stays visible while the queued regenerate is pending.
            mid = await get_player_postgame_summary("m1", 1001, lang="zh", account=acc, container=container)
            assert mid["summary"]["headline"] == OLD["headline"] and mid["regenerating"] is True
            assert await drain_ai_queue(dbm, svc, container.accounts, container.events) == 1
        got = await get_player_postgame_summary("m1", 1001, lang="zh", account=acc, container=container)
        assert got["summary"]["headline"] == "一个人送走对面" and got["stored"] is False
        await svc.aclose()
    finally:
        dbm.close()


@pytest.mark.asyncio
async def test_auto_generate_skips_when_a_review_is_saved(tmp_path: Path) -> None:
    from wows_bot.api.routes_radar import _maybe_auto_generate_self_summary

    container, dbm, svc, acc = _container(tmp_path)
    try:
        _save_old(container.accounts)
        with respx.mock(assert_all_called=False) as router:
            llm = router.post("https://llm.test/v1/chat/completions").mock(return_value=httpx.Response(500))
            await _maybe_auto_generate_self_summary(container, match_id="m1", account=acc, lang="zh")
            assert await drain_ai_queue(dbm, svc, container.accounts) == 0
            assert not llm.called
        await svc.aclose()
    finally:
        dbm.close()
