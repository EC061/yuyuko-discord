"""Backends without native `response_format` support: schema-in-prompt, fenced JSON, thinking budget."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx
from ai_queue_helpers import drain_ai_queue
from test_ai_summary_persistence import _container
from test_ai_summary_queue import LLM_URL, NEW, _trigger

from wows_bot.config import Settings
from wows_bot.services.llm_prompts import POSTGAME_SUMMARY_JSON_SCHEMA, build_llm_messages
from wows_bot.services.llm_summary import parse_llm_json


@pytest.mark.parametrize(
    "content",
    [
        '{"a": 1}',
        '  {"a": 1}\n',
        '```json\n{"a": 1}\n```',
        '```JSON\n{"a": 1}\n```\n',
        '```\n{"a": 1}\n```',
    ],
)
def test_parse_llm_json_accepts_raw_and_fenced_objects(content: str) -> None:
    assert parse_llm_json(content) == {"a": 1}


@pytest.mark.parametrize("content", ['```json\n{"a": 1}', 'Here you go:\n```json\n{"a": 1}\n```', "```json {\"a\": 1} ```"])
def test_parse_llm_json_rejects_unterminated_or_wrapped_fences(content: str) -> None:
    with pytest.raises(ValueError):
        parse_llm_json(content)


@pytest.mark.parametrize("lang", ["zh", "en"])
def test_system_prompt_carries_the_output_schema(lang: str) -> None:
    system = build_llm_messages({"lang": lang}, lang)[0]
    assert system["role"] == "system"
    schema = json.dumps(POSTGAME_SUMMARY_JSON_SCHEMA, ensure_ascii=False, separators=(",", ":"))
    assert system["content"].endswith(schema)
    assert "no markdown fences" in system["content"]


def test_thinking_defaults_leave_room_for_reasoning(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("LLM_REASONING_EFFORT", raising=False)
    monkeypatch.delenv("LLM_MAX_TOKENS", raising=False)
    s = Settings(_env_file=None)
    assert s.llm_reasoning_effort == "low"
    assert s.llm_max_tokens >= 4096
    monkeypatch.setenv("LLM_MAX_TOKENS", "8192")
    assert Settings(_env_file=None).llm_max_tokens == 8192


@pytest.mark.asyncio
async def test_fenced_reply_is_published_and_request_sends_effort(tmp_path: Path) -> None:
    from wows_bot.api.routes_radar import get_player_postgame_summary

    container, dbm, svc, acc = _container(tmp_path)
    svc.reasoning_effort = "low"
    seen: list[dict[str, Any]] = []

    def _fenced(req: httpx.Request) -> httpx.Response:
        seen.append(json.loads(req.content))
        content = "```json\n" + json.dumps(NEW, ensure_ascii=False) + "\n```"
        return httpx.Response(200, json={"choices": [{"finish_reason": "stop", "message": {"content": content}}]})

    try:
        await _trigger(container, acc)
        with respx.mock:
            respx.post(LLM_URL).mock(side_effect=_fenced)
            assert await drain_ai_queue(dbm, svc, container.accounts) == 1
        got = await get_player_postgame_summary("m1", 1001, lang="zh", account=acc, container=container)
        assert got["status"] == "ready" and got["summary"]["headline"] == NEW["headline"]
        assert len(seen) == 1
        assert seen[0]["reasoning_effort"] == "low"
        assert seen[0]["response_format"]["json_schema"]["name"] == "postgame_summary_v2"
        await svc.aclose()
    finally:
        dbm.close()
