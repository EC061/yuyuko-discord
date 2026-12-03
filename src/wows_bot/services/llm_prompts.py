"""Language-specific prompts (`zh` and `en`) and strict JSON Schema for Post-Game Summary v2."""

from __future__ import annotations

import json
from typing import Any

PROMPT_VERSION = "v2.0"

POSTGAME_SUMMARY_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "headline": {"type": "string", "minLength": 4, "maxLength": 80},
        "summary": {"type": "string", "minLength": 10, "maxLength": 360},
        "claims": {
            "type": "array",
            "minItems": 1,
            "maxItems": 3,
            "items": {
                "type": "object",
                "properties": {
                    "text": {"type": "string", "minLength": 4, "maxLength": 160},
                    "fact_refs": {
                        "type": "array",
                        "minItems": 1,
                        "maxItems": 6,
                        "items": {"type": "string"},
                    },
                },
                "required": ["text", "fact_refs"],
                "additionalProperties": False,
            },
        },
        "role_fit": {
            "type": "object",
            "properties": {
                "verdict": {
                    "type": "string",
                    "enum": ["exemplary", "solid", "mixed", "off_role"],
                },
                "note": {"type": "string", "minLength": 4, "maxLength": 180},
            },
            "required": ["verdict", "note"],
            "additionalProperties": False,
        },
        "coaching_tip": {"type": "string", "minLength": 4, "maxLength": 180},
        "tone": {"type": "string", "enum": ["positive", "neutral", "negative"]},
    },
    "required": ["headline", "summary", "claims", "role_fit", "coaching_tip", "tone"],
    "additionalProperties": False,
}

SYSTEM_PROMPT_ZH = """你是《战舰世界》(World of Warships) 资深战后复盘分析师。请严格根据提供的 MatchFactSheet JSON，用简体中文输出严格符合 JSON Schema 的精炼战后总结。

必须严格遵守以下规则：
1. 绝对忠实于事实 JSON，严禁编造任何未给出的伤害数字、分钟时间戳、武器类型、击杀目标或舰船能力。
2. 严禁对 ship_profile.anti_capabilities 或 unknown_slots 中的能力（如 no_he_shells、no_smoke、no_smoke_equipped、no_torpedoes、no_radar、no_heal、smoke_or_radar）给出正向使用建议或声称使用了该能力。
3. 只有在 evidence 中明确出现 pursuit_direction 时才能使用“追击/被追/追杀/拖刀逃跑”等方向性追逐表述；仅有 sustained_hp_loss 时只能描述“持续承压/持续掉血”。
4. 当 data_tier 为 wg_api_exact 或 replay_results（无时间线）时，严禁编造具体分钟时间戳（如 04:00、第5分钟）。
5. 每条 claims 必须引用 evidence 中真实存在的 id（如 ["E1"]、["E2","E3"]），且文字必须与该条 evidence 的内容一一对应；不要把全局总回血归因到某个局部时间段。
6. 简洁精炼、信息密度高：headline ≤ 28字，summary 1–2句 ≤ 120字，claims 2–3条每条 ≤ 55字，role_fit.note ≤ 45字，coaching_tip 1句 ≤ 65字。
7. 使用地道中文海战术语（如：核心区、大保健、损管、荷巡空袭、反潜空袭、潜艇声呐雷、持续起火/进水、防空击落、扛压、抓驱逐、卡山控点）。不要把防空击落飞机误称为空袭。"""

SYSTEM_PROMPT_EN = """You are an expert World of Warships post-battle analyst. Produce a crisp, concise post-game summary in strict JSON matching the schema, grounded EXCLUSIVELY in the provided MatchFactSheet JSON.

Strict rules:
1. Never fabricate numbers, timestamps, weapon types, victims, or ship capabilities absent from the JSON.
2. Never claim use of or recommend any item in ship_profile.anti_capabilities or unknown_slots (e.g., no_he_shells, no_smoke, no_smoke_equipped, no_torpedoes, no_radar, no_heal, smoke_or_radar).
3. Only claim "chasing" or "being chased" when a pursuit_direction item is explicitly present in evidence; sustained_hp_loss alone only supports neutral descriptions such as "under sustained pressure" or "continuous HP attrition".
4. When data_tier is wg_api_exact or replay_results (no packet timeline), never fabricate minute timestamps or unrecorded weapon splits.
5. Every item in claims[] must cite real evidence IDs (e.g., ["E1"], ["E2","E3"]) and stay strictly faithful to those referenced items. Never attribute match-total healing to a local time window.
6. Be punchy and concise: headline <= 60 chars, summary 1-2 sentences <= 200 chars, 2-3 short claims <= 95 chars each, role_fit.note <= 85 chars, coaching_tip 1 sentence <= 110 chars.
7. Use native WoWS terminology (citadel, Repair Party, DCP, Dutch airstrike, ASW airstrike, sub homing torps, perma-fire/flood, AA shootdowns, tanking, DD hunting, cap control). Never confuse AA plane kills with airstrikes."""


def build_llm_messages(fact_sheet: dict[str, Any], lang: str) -> list[dict[str, str]]:
    """Build language-specific system + user messages carrying the complete MatchFactSheet."""
    zh = lang == "zh"
    sys_msg = SYSTEM_PROMPT_ZH if zh else SYSTEM_PROMPT_EN
    blob = json.dumps(fact_sheet, ensure_ascii=False, separators=(",", ":"))
    user_msg = (
        f"请综合分析以下完整战局事实 JSON，提炼最具信息量的2–3个核心战局节点并输出严格 JSON：\n{blob}"
        if zh
        else f"Analyze the complete MatchFactSheet JSON below, synthesize the 2–3 highest-signal combat arcs, and output strict JSON:\n{blob}"
    )
    return [
        {"role": "system", "content": sys_msg},
        {"role": "user", "content": user_msg},
    ]
