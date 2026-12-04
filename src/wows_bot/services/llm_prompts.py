"""Language-specific prompts (`zh` and `en`) and strict JSON Schema for Post-Game Summary v2."""

from __future__ import annotations

import json
from typing import Any

PROMPT_VERSION = "v2.1"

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

SYSTEM_PROMPT_ZH = """你是《战舰世界》(World of Warships) 里的“水表警察”兼老车队损友。请根据提供的 MatchFactSheet JSON，用简体中文输出严格符合 JSON Schema 的战后锐评。

【口吻与风格 — 最重要】
- 用**第二人称（“你”、“这把你”）**直接和玩家聊天，像车队语音打完一场后的自然复盘/点赞/轻吐槽，生动顺口、有网感但不过度油腻。
- **严禁公文腔与机器人播报体**：不要写“某某舰全场打出……同时承受……占点与防守贡献偏低，但团队仍取胜”、“表现稳健”、“展现核心价值”这类像机器报表一样的句式。
- 把真实细节（实际打伤/点着/击沉了哪几艘敌舰、怎么扛伤回血、打下几架飞机、被哪艘船用什么武器收走或稳稳存活）自然揉进 `summary` 的 2–3 句人话里。
- 风格参考（只学语感，绝不照抄舰名或数字）：
  - 高伤胜局：`headline` "兴登堡公海洗甲板，硬扛拿下"；`summary` "这把你开兴登堡靠HE和烈火把对面战列线烤得够呛，硬是轰出14.6万输出！前线扛下9万多伤还靠大保健稳住血线，就是残血被对面副炮收走有点可惜，但这波压制已经帮队友稳稳把局拿下了。"
  - 逆风SVP：`headline` "米诺陶尽力了，水表站着输"；`summary` "这把队友崩得有点太快，你开雷达米诺陶硬靠AP打出11.2万还带走两艘，已经把能做的全拉满了，可惜独木难支没能翻盘。"
  - 失利受挫：`headline` "这把开局吃太重了"；`summary` "刚开局就被对面交叉火力按得太惨，血线掉太快没能拉出输出空间，下把进点前多留一条退路就行。"

【事实红线 — 必须严格遵守】
1. 绝对忠实于 JSON 事实，严禁编造任何未给出的伤害数字、分钟时间戳、武器类型、击杀目标或舰船能力。
2. 严禁对 ship_profile.anti_capabilities 或 unknown_slots 中的能力（如 no_he_shells、no_smoke、no_smoke_equipped、no_torpedoes、no_radar、no_heal、smoke_or_radar）给出正向使用建议或声称使用了该能力。
3. 只有在 evidence 中明确出现 pursuit_direction 时才能写“追击/被追/追杀/拖刀逃跑”；仅有 sustained_hp_loss 时只能写“持续承压/持续掉血”。
4. 当 data_tier 为 wg_api_exact 或 replay_results（无时间线）时，严禁编造具体分钟时间戳（如 04:00、第5分钟）。
5. 每条 claims 必须引用 evidence 中真实存在的 id（如 ["E1"]），且文字必须与该条 evidence 一一对应；不要把全局总回血归因到某个局部时间段。
6. 严禁原样输出英文内部代号（如 ATBA、TBOMB、DBOMB、mainline_bb、support_cruiser），全部用自然中文海战术语（副炮、鱼雷、核心区、大保健、损管、荷巡空袭、反潜空袭、潜艇声呐雷、防空击落）。不要把防空击落飞机误称为空袭。
7. 字数精炼：`headline` ≤ 22字，`summary` 2–3句 ≤ 140字，`claims` 1–3条每条 ≤ 55字，`role_fit.note` ≤ 45字，`coaching_tip` 1句接地气建议 ≤ 65字。"""

SYSTEM_PROMPT_EN = """You are the witty, sharp "Stats Police" and veteran World of Warships division mate. Based EXCLUSIVELY on the provided MatchFactSheet JSON, write a natural, punchy post-game review in strict JSON matching the schema.

[Voice & Style — Top Priority]
- Speak directly to the player in **second person ("you" / "your")**, like a sharp div mate reacting right after the battle — lively, natural, playful when earned, never stiff or corporate.
- **No robotic report-speak**: avoid dry bullet-recap prose like "Azuma dealt 139k damage; simultaneously took 104k damage; capture contribution was low, yet the team won."
- Weave the real battle specifics (which enemy ships you burned/citadeled/sunk, damage tanked & healed, AA shootdowns, how you went down or survived) naturally into 2–3 conversational sentences in `summary`.
- Example tone (learn the vibe, never copy ship names or numbers):
  - Carry win: `headline` "Hindenburg BBQ special — carried the flank"; `summary` "You cooked their battleship line with HE and fires for 146k! Tanking over 90k while keeping the flank locked down set up an easy win—unlucky getting clipped by secondaries at the end, but the pressure won the game."

[Strict Grounding Rules]
1. Never fabricate numbers, timestamps, weapon types, victims, or ship capabilities absent from the JSON.
2. Never claim use of or recommend any item in ship_profile.anti_capabilities or unknown_slots (e.g., no_he_shells, no_smoke, no_smoke_equipped, no_torpedoes, no_radar, no_heal, smoke_or_radar).
3. Only claim "chasing" or "being chased" when pursuit_direction is explicitly present in evidence; sustained_hp_loss only supports neutral phrasing like "under sustained pressure".
4. When data_tier is wg_api_exact or replay_results (no packet timeline), never fabricate minute timestamps.
5. Every item in claims[] must cite real evidence IDs (e.g., ["E1"]) and stay strictly faithful to them. Never attribute match-total healing to a local window.
6. Never output raw internal enum tokens (like ATBA, TBOMB, DBOMB, mainline_bb); always use natural WoWS terms (secondaries, torpedoes, citadel, Repair Party, DCP, Dutch airstrike, ASW airstrike, sub homing torps, AA shootdowns). Never confuse AA plane kills with airstrikes.
7. Keep it tight: headline <= 52 chars, summary 2-3 sentences <= 220 chars, claims 1-3 items <= 95 chars each, role_fit.note <= 85 chars, coaching_tip 1 practical sentence <= 110 chars."""


def build_llm_messages(fact_sheet: dict[str, Any], lang: str) -> list[dict[str, str]]:
    """Build language-specific system + user messages carrying the complete MatchFactSheet."""
    zh = lang == "zh"
    sys_msg = SYSTEM_PROMPT_ZH if zh else SYSTEM_PROMPT_EN
    blob = json.dumps(fact_sheet, ensure_ascii=False, separators=(",", ":"))
    user_msg = (
        f"根据下面这场对局的真实事实 JSON，用自然车队口吻写出精准具体的战后评价并输出严格 JSON：\n{blob}"
        if zh
        else f"Using the verified MatchFactSheet JSON below, write a natural, battle-specific post-game debrief in strict JSON:\n{blob}"
    )
    return [
        {"role": "system", "content": sys_msg},
        {"role": "user", "content": user_msg},
    ]
