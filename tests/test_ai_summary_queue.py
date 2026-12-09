"""Durable `wows_ai_summary` queue: atomic claim+enqueue, delivery fencing, retries, alias dedup."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx
from ai_queue_helpers import drain_ai_queue
from fastapi import Response
from test_ai_summary_persistence import _container

LLM_URL = "https://llm.test/v1/chat/completions"
NEW = {"headline": "后期连续点名，一个人送走对面", "summary": "这把你一个人把对面送回港口。", "tone": "positive",
       "claims": [{"text": "打出12万伤害", "fact_refs": ["E1"]}]}


def _ok() -> httpx.Response:
    return httpx.Response(200, json={"choices": [{"finish_reason": "stop", "message": {
        "content": json.dumps(NEW, ensure_ascii=False)}}]})


def _row(accounts: Any) -> dict[str, Any]:
    rows = accounts.db.query("SELECT status, lease_token, lease_expires_at, summary_json FROM match_ai_summaries")
    assert len(rows) == 1
    return dict(rows[0])


async def _trigger(container: Any, acc: Any) -> tuple[Response, dict[str, Any]]:
    from wows_bot.api.routes_radar import trigger_player_postgame_summary

    resp = Response()
    body = await trigger_player_postgame_summary("m1", 1001, resp, lang="zh", force=False, account=acc,
                                                 container=container)
    return resp, body


def _claim(dbm: Any) -> Any:
    job = dbm.ai_summary_queue.claim_one("t")
    assert job is not None
    return job


@pytest.mark.asyncio
async def test_click_is_pending_everywhere_and_survives_leaving_the_page(tmp_path: Path) -> None:
    from wows_bot.api.routes_radar import get_player_postgame_summary

    container, dbm, svc, acc = _container(tmp_path)
    try:
        resp, body = await _trigger(container, acc)
        assert resp.status_code == 202 and body["status"] == "pending"
        # Nothing ran in-process: the job waits in the durable queue, and any replica reads "pending".
        got = await get_player_postgame_summary("m1", 1001, lang="zh", account=acc, container=container)
        assert got["status"] == "pending"
        # A second click does not enqueue a second job.
        resp2, body2 = await _trigger(container, acc)
        assert resp2.status_code == 202 and body2["status"] == "pending"
        with respx.mock:
            respx.post(LLM_URL).mock(return_value=_ok())
            assert await drain_ai_queue(dbm, svc, container.accounts) == 1
        got = await get_player_postgame_summary("m1", 1001, lang="zh", account=acc, container=container)
        assert got["status"] == "ready" and got["summary"]["headline"] == NEW["headline"]
        await svc.aclose()
    finally:
        dbm.close()


@pytest.mark.asyncio
async def test_enqueue_failure_rolls_back_the_claim(tmp_path: Path) -> None:
    container, dbm, svc, acc = _container(tmp_path)
    try:
        class Boom:
            def enqueue(self, *_a: Any, **_k: Any) -> None:
                raise RuntimeError("queue down")

        with pytest.raises(RuntimeError):
            container.accounts.claim_and_enqueue_ai_summary_job(
                queue=Boom(), payload={}, alias_battle_keys=[], deployment_scope="prod", battle_key="bk",
                subject_account_db_id=1001, lang="zh", input_revision="r", model_id="m", prompt_version="p",
                schema_version=1, lease_token="tok", lease_ttl_seconds=600,
            )
        assert container.accounts.db.query("SELECT COUNT(*) AS c FROM match_ai_summaries")[0]["c"] == 0
        await svc.aclose()
    finally:
        dbm.close()


@pytest.mark.asyncio
async def test_crashed_delivery_is_taken_over_and_stale_delivery_is_fenced(tmp_path: Path) -> None:
    container, dbm, svc, acc = _container(tmp_path)
    try:
        await _trigger(container, acc)
        payload = _claim(dbm).payload
        key = payload["key"]
        acc_repo = container.accounts
        # Delivery A takes the lease and then "crashes" (never acks / publishes).
        assert acc_repo.takeover_ai_summary_lease(
            **key, request_token=payload["request_token"], exec_token=payload["request_token"] + ":a",
            lease_ttl_seconds=svc.execution_lease_seconds(), deadline_at=payload["deadline_at"],
        ) == "ok"
        # Its lease even lapses before the redelivery arrives: the request is still recoverable.
        with acc_repo.db.transaction() as tx:
            tx.execute("UPDATE match_ai_summaries SET lease_expires_at = 1")
        # Redelivery B runs the same payload: it takes over A's live lease and publishes.
        with respx.mock:
            respx.post(LLM_URL).mock(return_value=_ok())
            assert await svc.run_queued_job(payload, accounts_repo=acc_repo) == ("ack", 0)
        assert _row(acc_repo)["status"] == "ready"
        # A's late write is fenced off by its token.
        assert not acc_repo.publish_ai_summary(**key, lease_token=payload["request_token"] + ":a",
                                               generator_kind="llm", summary={"headline": "stale"})
        assert json.loads(_row(acc_repo)["summary_json"])["headline"] == NEW["headline"]
        # Redelivery after publish but before ack: nothing to do, no LLM call.
        with respx.mock(assert_all_called=False) as router:
            llm = router.post(LLM_URL).mock(return_value=_ok())
            assert await svc.run_queued_job(payload, accounts_repo=acc_repo) == ("ack", 0)
            assert not llm.called
        await svc.aclose()
    finally:
        dbm.close()


@pytest.mark.asyncio
async def test_transient_failure_retries_then_records_cooldown(tmp_path: Path) -> None:
    container, dbm, svc, acc = _container(tmp_path)
    try:
        await _trigger(container, acc)
        payload = _claim(dbm).payload
        with respx.mock:
            respx.post(LLM_URL).mock(return_value=httpx.Response(503))
            action, delay = await svc.run_queued_job(payload, accounts_repo=container.accounts, attempt=1,
                                                     max_attempts=4)
            assert action == "retry" and delay > 0
            assert _row(container.accounts)["status"] == "pending"
            # Last attempt: settle as a cooldown so the client stops waiting.
            assert await svc.run_queued_job(payload, accounts_repo=container.accounts, attempt=4,
                                            max_attempts=4) == ("ack", 0)
        row = _row(container.accounts)
        assert row["status"] == "failed_cooldown" and row["lease_token"] is None
        await svc.aclose()
    finally:
        dbm.close()


@pytest.mark.asyncio
async def test_job_past_deadline_or_for_another_prompt_is_not_run(tmp_path: Path) -> None:
    container, dbm, svc, acc = _container(tmp_path)
    try:
        await _trigger(container, acc)
        payload = _claim(dbm).payload
        with respx.mock(assert_all_called=False) as router:
            llm = router.post(LLM_URL).mock(return_value=_ok())
            late = {**payload, "deadline_at": int(time.time()) + 5}
            assert await svc.run_queued_job(late, accounts_repo=container.accounts) == ("ack", 0)
            # The late request is settled (not left "pending" with an empty queue).
            assert container.accounts.db.query("SELECT COUNT(*) AS c FROM match_ai_summaries")[0]["c"] == 0
            await _trigger(container, acc)
            payload = _claim(dbm).payload
            other = {**payload, "key": {**payload["key"]}}
            svc.model = "some-other-model"
            other["key"]["model_id"] = "qwen3.8-flash-next"
            assert await svc.run_queued_job(other, accounts_repo=container.accounts) == ("ack", 0)
            assert not llm.called
        # The mismatched request was given back, so a later click can claim it again.
        assert container.accounts.db.query("SELECT COUNT(*) AS c FROM match_ai_summaries")[0]["c"] == 0
        await svc.aclose()
    finally:
        dbm.close()


@pytest.mark.asyncio
async def test_live_job_under_alias_key_blocks_a_second_job(tmp_path: Path) -> None:
    container, dbm, svc, acc = _container(tmp_path)
    try:
        common = dict(deployment_scope="prod", subject_account_db_id=1001, lang="zh", model_id="m",
                      prompt_version="p", schema_version=1, lease_ttl_seconds=600)
        ok, _ = container.accounts.claim_and_enqueue_ai_summary_job(
            queue=dbm.ai_summary_queue, payload={"type": "x"}, alias_battle_keys=[], battle_key="corr:na:c1",
            input_revision="r1", lease_token="t1", **common,
        )
        assert ok
        ok2, existing = container.accounts.claim_and_enqueue_ai_summary_job(
            queue=dbm.ai_summary_queue, payload={"type": "x"}, alias_battle_keys=["corr:na:c1"],
            battle_key="arena:na:42", input_revision="r2", lease_token="t2", **common,
        )
        assert not ok2 and existing is not None and existing["status"] == "pending"
        assert dbm.ai_summary_queue.claim_batch("t", 10).__len__() == 1
        await svc.aclose()
    finally:
        dbm.close()


@pytest.mark.asyncio
async def test_worker_runs_and_acks_a_queued_job(tmp_path: Path) -> None:
    import asyncio
    from types import SimpleNamespace

    from wows_bot.services.worker import WorkerRunner

    container, dbm, svc, acc = _container(tmp_path)
    try:
        await _trigger(container, acc)
        job = _claim(dbm)
        assert int(job.attempts) == 1
        runner = WorkerRunner(
            settings=SimpleNamespace(llm_max_concurrency=1), repo=container.repo, poller=None,  # type: ignore[arg-type]
            renderer=None, deliver_image=None, accounts_repo=container.accounts,  # type: ignore[arg-type]
            events=container.events, llm_summary=svc,
        )
        slots = asyncio.Semaphore(0)
        with respx.mock:
            respx.post(LLM_URL).mock(return_value=_ok())
            await runner._run_ai_summary_job(job, slots)
        assert _row(container.accounts)["status"] == "ready"
        assert slots._value == 1  # capacity handed back
        assert dbm.ai_summary_queue.claim_one("t") is None  # acked, never redelivered
        await svc.aclose()
    finally:
        dbm.close()


@pytest.mark.asyncio
async def test_post_reports_cooldown_when_a_concurrent_delivery_just_failed(tmp_path: Path) -> None:
    container, dbm, svc, acc = _container(tmp_path)
    try:
        await _trigger(container, acc)
        payload = _claim(dbm).payload
        with respx.mock:
            respx.post(LLM_URL).mock(return_value=httpx.Response(503))
            await svc.run_queued_job(payload, accounts_repo=container.accounts, attempt=4, max_attempts=4)
        resp, body = await _trigger(container, acc)
        assert body["status"] == "failed_cooldown" and resp.status_code != 202
        await svc.aclose()
    finally:
        dbm.close()


@pytest.mark.asyncio
async def test_consumer_loop_claims_runs_and_stops(tmp_path: Path) -> None:
    import asyncio
    from types import SimpleNamespace

    from wows_bot.services.worker import WorkerRunner

    container, dbm, svc, acc = _container(tmp_path)
    try:
        await _trigger(container, acc)
        runner = WorkerRunner(
            settings=SimpleNamespace(llm_max_concurrency=2), repo=container.repo, poller=None,  # type: ignore[arg-type]
            renderer=None, deliver_image=None, accounts_repo=container.accounts,  # type: ignore[arg-type]
            events=container.events, llm_summary=svc,
        )
        with respx.mock:
            respx.post(LLM_URL).mock(return_value=_ok())
            loop_task = asyncio.create_task(runner._consume_ai_summary_queue())
            for _ in range(100):
                if _row(container.accounts)["status"] == "ready":
                    break
                await asyncio.sleep(0.05)
            runner._stop.set()
            await asyncio.wait_for(loop_task, timeout=3)
        assert _row(container.accounts)["status"] == "ready"
        assert dbm.ai_summary_queue.claim_one("t") is None
        await svc.aclose()
    finally:
        dbm.close()


@pytest.mark.asyncio
async def test_staging_api_only_replica_runs_in_process_without_shared_queue(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio

    from wows_bot.api import routes_radar

    container, dbm, svc, acc = _container(tmp_path)
    container.settings = container.settings.model_copy(
        update={"wg_auth_origin": "staging", "workers_enabled": False}
    )

    async def _no_sleep(_s: float) -> None:
        return None

    monkeypatch.setattr(routes_radar.asyncio, "sleep", _no_sleep)
    try:
        async with container.events.subscribe(acc.id) as queue_events:
            with respx.mock:
                respx.post(LLM_URL).mock(side_effect=[httpx.Response(503), _ok()])
                resp, body = await _trigger(container, acc)
                assert resp.status_code == 202 and body["status"] == "pending"
                # Staging API-only replica must NOT enqueue into the shared prod worker queue.
                assert dbm.ai_summary_queue.claim_one("prod-worker") is None
                if routes_radar._SUMMARY_BG_TASKS:
                    await asyncio.gather(*list(routes_radar._SUMMARY_BG_TASKS))
            assert _row(container.accounts)["status"] == "ready"
            evts = []
            while not queue_events.empty():
                evts.append(queue_events.get_nowait())
            assert any(e.get("type") == "radar.summary_ready" and e.get("status") == "ready" for e in evts)
        await svc.aclose()
    finally:
        dbm.close()
