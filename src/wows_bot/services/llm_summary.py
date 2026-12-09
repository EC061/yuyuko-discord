"""Local Qwen 3.8 Flash LLM summary client, 6-check Evidence-Ref Grounding Gate & battle-scoped worker."""

from __future__ import annotations

import asyncio
import dataclasses
import json
import re
import time
import uuid
from typing import Any

import httpx
from loguru import logger

from wows_bot.services.llm_prompts import (
    POSTGAME_SUMMARY_JSON_SCHEMA,
    PROMPT_VERSION,
    build_llm_messages,
)
from wows_bot.services.postgame_analyzer import (
    FACT_SHEET_SCHEMA_VERSION,
    build_deterministic_summary_v2,
)
from wows_bot.services.ship_profiles import ResolvedShipProfile

MAX_LLM_RESPONSE_BYTES = 64 * 1024

# AI reviews are keyed by battle/subject/lang/input revision/model/prompt/schema, so they are
# deployment-independent. Prod and the staging (dev) replica share one SQLite DB and must read and
# write the same rows, otherwise a review generated on one is invisible on the other.
AI_SUMMARY_SCOPE = "prod"

# Durable queue job payload format (`wows_ai_summary`). Bump when the payload shape changes.
AI_JOB_PAYLOAD_VERSION = 1
AI_JOB_TYPE = "generate_ai_summary"


class TransientLLMError(Exception):
    """Upstream LLM hiccup (429/5xx, timeout, connection error, open circuit) worth retrying."""


def parse_llm_json(content: str) -> Any:
    """Parse model output as JSON, accepting one surrounding Markdown code fence.

    Backends without native `response_format` enforcement often wrap the object in ```json ... ```.
    """
    text = content.strip()
    if text.startswith("```"):
        first, newline, rest = text.partition("\n")
        body, newline_end, last = rest.rpartition("\n")
        if newline and newline_end and first.strip().lower() in ("```", "```json") and last.strip() == "```":
            text = body.strip()
    return json.loads(text)

_CONTROL_AND_BIDI_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff]")
_HTML_TAG_RE = re.compile(r"<[^>]{1,80}>")
_NEG_ZH = re.compile(r"(没有|无|未带|无法|不能|不具备|缺少|没带|并非|无烟|没有烟|非)")
_NEG_EN = re.compile(r"\b(no|without|lacks?|cannot|can't|doesn't have|don't have|unequipped|not equipped)\b", re.I)
_TIMESTAMP_RE = re.compile(r"(\b\d{1,2}:\d{2}\b|第\s*\d+\s*分|\b\d+\s*min(ute)?s?\b)", re.I)
_PURSUIT_ZH = re.compile(r"(追击|被追|追杀|拖刀逃|逃跑)")
_PURSUIT_EN = re.compile(r"\b(chasing|being chased|pursuing|pursued|fleeing)\b", re.I)
_LARGE_NUM_RE = re.compile(r"(?<![\d,.])(\d+(?:,\d{3})*(?:\.\d+)?)\s*(万|[kKmM](?![A-Za-z]))?(?!\d|,\d)")
# Hyphenated hull names (U-2501, Z-52) are names, not stats; "1v3" is one story quantity.
_HULL_NAME_RE = re.compile(r"(?<![A-Za-z0-9])[A-Z][A-Za-z]*-\d+[A-Za-z]?(?![A-Za-z0-9])")
# Fixed idioms with numerals are prose, not stats.
_ZH_NUM_IDIOMS = ("三番五次", "三心二意", "七上八下", "九死一生", "四面八方", "十拿九稳", "五花八门", "一五一十", "三下五除二", "千钧一发", "千方百计", "乱七八糟", "八面玲珑", "一干二净")
_MATCHUP_RE = re.compile(r"\d+\s*[vV]\s*\d+")
_NUM_TOKEN_RE = re.compile(r"\d+(?:,\d{3})*(?:\.\d+)?")
_ZH_DIGITS = "零一二两三四五六七八九十百千万"
# Written Chinese counts ("五杀", "两艘", "十几发"); a bare "一" is a determiner, not a stat.
_ZH_QTY_RE = re.compile(
    rf"(?:[二两三四五六七八九十百千万][{_ZH_DIGITS}几]*|一[十百千万][{_ZH_DIGITS}几]*)\s*(?:杀|艘|架|发|次|处|条|个核心)"
)
_EN_QTY_RE = re.compile(
    r"\b(?:one|a single|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)\s+"
    r"(?:kills?|frags?|fires?|floods?|citadels?|torps?|torpedoes|planes|ships|hits)\b",
    re.I,
)
# The summary narrates; at most one quantity, and only when it is the story ("5 杀", "1v3").
MAX_SUMMARY_QUANTITIES = 1


def _extract_numeric_values(obj: Any) -> list[float]:
    nums: list[float] = []
    if isinstance(obj, bool) or obj is None:
        return nums
    if isinstance(obj, (int, float)):
        nums.append(float(obj))
    elif isinstance(obj, dict):
        for v in obj.values():
            nums.extend(_extract_numeric_values(v))
    elif isinstance(obj, list):
        for v in obj:
            nums.extend(_extract_numeric_values(v))
    return nums


def _extract_claim_large_quantities(text: str) -> list[float]:
    out: list[float] = []
    for m in _LARGE_NUM_RE.finditer(text):
        raw_num = m.group(1).replace(",", "")
        unit = m.group(2) or ""
        try:
            val = float(raw_num)
        except ValueError:
            continue
        if unit == "万":
            val *= 10_000.0
        elif unit in ("k", "K"):
            val *= 1_000.0
        elif unit in ("m", "M"):
            val *= 1_000_000.0
        if val >= 1000.0:
            out.append(val)
    return out


def _count_quantities(text: str) -> int:
    """Stat-like quantities in visible prose (digits, matchups, written zh/en counts), minus hull names."""
    t = _HULL_NAME_RE.sub(" ", text)
    for idiom in _ZH_NUM_IDIOMS:
        t = t.replace(idiom, " ")
    n = len(_MATCHUP_RE.findall(t))
    t = _MATCHUP_RE.sub(" ", t)
    return n + len(_NUM_TOKEN_RE.findall(t)) + len(_ZH_QTY_RE.findall(t)) + len(_EN_QTY_RE.findall(t))


_LATE_WORDS_ZH = ("最后", "收尾", "最终", "临了", "尾声", "残局")
_EARLY_WORDS_ZH = ("开局", "一上来", "一开始", "开场")
_LATE_WORDS_EN = re.compile(r"\b(finally|at the end|to close it out|late game|in the end|endgame)\b", re.I)
_EARLY_WORDS_EN = re.compile(r"\b(early on|opened with|right away|from the start|at the start)\b", re.I)
_KILL_VERBS_ZH = re.compile(r"(击沉|击杀|送走|抬走|带走|收掉|干掉|收割|收走|拿下|送回港|带回港|秒了|点名送)")
_KILL_VERBS_EN = re.compile(r"\b(sank|sunk|sink|sinks|killed|kill|deleted|delete|finished off|took out|sent .{0,20}back to port)\b", re.I)
_CLAUSE_SPLIT = re.compile(r"[。！？；，、!?;,\n]|\.(?=\s|$)")
_TIME_KEYS_SEC = ("at_sec", "start_sec", "kill_t_sec", "t_sec")
_MMSS_RE = re.compile(r"\b(\d{1,2}):(\d{2})\b")
_MIN_RE = re.compile(r"(?:第\s*(\d+)\s*分|\b(\d+)\s*min(?:ute)?s?\b)", re.I)


def _cited_times_sec(evs: list[dict[str, Any]]) -> list[int]:
    out: list[int] = []
    for e in evs:
        for k in _TIME_KEYS_SEC:
            v = e.get(k)
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                out.append(int(v))
        if isinstance(e.get("start_ms"), (int, float)):
            out.append(int(e["start_ms"]) // 1000)
        for sub in e.get("events") or []:
            if isinstance(sub, dict) and isinstance(sub.get("t_sec"), (int, float)):
                out.append(int(sub["t_sec"]))
    return out


def _claim_times_match(text: str, cited: list[int]) -> bool:
    """Every clock time in a claim must match a cited event (mm:ss ±15 s, whole minutes ±60 s)."""
    for m in _MMSS_RE.finditer(text):
        t = int(m.group(1)) * 60 + int(m.group(2))
        if not any(abs(t - c) <= 15 for c in cited):
            return False
    for m in _MIN_RE.finditer(text):
        t = int(m.group(1) or m.group(2)) * 60
        if not any(abs(t - c) <= 60 for c in cited):
            return False
    return True


def _sunk_phases(evidence: list[dict[str, Any]]) -> dict[str, str]:
    out: dict[str, str] = {}
    for ev in evidence:
        if ev.get("kind") == "victim" and ev.get("killed") and ev.get("kill_phase") and ev.get("ship"):
            out[str(ev["ship"]).lower()] = str(ev["kill_phase"])
        if ev.get("kind") == "battle_arc":
            for e in ev.get("events") or []:
                if isinstance(e, dict) and e.get("event") == "you_sank" and e.get("ship") and e.get("phase"):
                    out.setdefault(str(e["ship"]).lower(), str(e["phase"]))
    return out


def _all_ship_names(evidence: list[dict[str, Any]]) -> list[str]:
    names = {str(ev["ship"]).lower() for ev in evidence if ev.get("ship")}
    for ev in evidence:
        for e in ev.get("events") or []:
            if isinstance(e, dict) and e.get("ship"):
                names.add(str(e["ship"]).lower())
    return sorted(names, key=len, reverse=True)


def _mentions(clause: str, names: list[str]) -> list[str]:
    """Ship names in a clause, longest first and non-overlapping (Bismarck B is not Bismarck)."""
    low = clause.lower()
    taken = [False] * len(low)
    found: list[str] = []
    for name in names:
        start = 0
        while (i := low.find(name, start)) >= 0:
            j = i + len(name)
            if not any(taken[i:j]):
                for x in range(i, j):
                    taken[x] = True
                found.append(name)
            start = j
    return found


def _timeline_order_issues(text: str, evidence: list[dict[str, Any]], lang: str) -> list[str]:
    """Reject early/late sequencing cues tied (same clause, with a kill verb) to a kill from another phase."""
    sunk = _sunk_phases(evidence)
    if not sunk:
        return []
    names = _all_ship_names(evidence)
    zh = lang == "zh"
    issues: list[str] = []
    for clause in _CLAUSE_SPLIT.split(text):
        if not clause.strip():
            continue
        if zh:
            late = any(w in clause for w in _LATE_WORDS_ZH)
            early = any(w in clause for w in _EARLY_WORDS_ZH)
            has_kill = bool(_KILL_VERBS_ZH.search(clause))
        else:
            late = bool(_LATE_WORDS_EN.search(clause))
            early = bool(_EARLY_WORDS_EN.search(clause))
            has_kill = bool(_KILL_VERBS_EN.search(clause))
        if not (late or early) or not has_kill:
            continue
        for name in _mentions(clause, names):
            phase = sunk.get(name)
            if phase is None:
                continue
            is_late = phase in ("后期", "late")
            is_early = phase in ("前期", "early")
            if (late and not is_late) or (early and not is_early):
                issue = f"timeline_order:{name}"
                if issue not in issues:
                    issues.append(issue)
    return issues


def _sanitize_text(text: str) -> str:
    cleaned = _CONTROL_AND_BIDI_RE.sub("", text or "")
    cleaned = _HTML_TAG_RE.sub("", cleaned)
    cleaned = cleaned.replace("PLAYER_SELF", "")
    return cleaned.strip()


_PASSIVE_ZH = re.compile(r"(被(?!你)|遭到|遭受|承受|吃满|吃了|吃着|扛着|扛住|硬扛|自己|死于)")
_PASSIVE_EN = re.compile(
    r"\b(got|was|were|getting|being|taking|took|suffer(?:ed|ing)?|from|by\s+(?!you\b)|enemy|incoming)\b",
    re.I,
)
_BY_YOU_ZH = re.compile(r"被你")
_BY_YOU_EN = re.compile(r"^\s*(?:down\s+)?by\s+you\b", re.I)
_PASSIVE_FOLLOW_ZH = re.compile(r"^(?:掉血|带走|烧死|扣血)")
_PASSIVE_FOLLOW_EN = re.compile(r"^\s*(?:down\s+)?by\s+(?!you\b)", re.I)
_OFFENSIVE_FIRE_ZH = re.compile(r"(烧烤|烤|点火|纵火|火海|火球|燃烧|点着|起火|烧(?!高香))")
_OFFENSIVE_FIRE_EN = re.compile(
    r"\b(grill(?:ed|ing|s)?|roast(?:ed|ing|s)?|bbq|barbecue|cookout|torch(?:ed|ing|es)?|"
    r"arson(?:ist)?|firestarter|set(?:ting)?\s+(?:\w+\s+){0,2}fires?|"
    r"start(?:ed|ing)?\s+(?:\w+\s+){0,2}fires?|"
    r"burn(?:ed|ing|s)?\s+(?:them|their|enemy|reds?|bbs?|cruisers?|battleships?|dds?|destroyers?|down|alive|all\s+game|by\s+you))\b",
    re.I,
)
_OFFENSIVE_HE_ZH = re.compile(r"(HE弹|高爆|洗甲板|喷火|(?<![A-Za-z])HE(?![A-Za-z]))")
_OFFENSIVE_HE_EN = re.compile(
    r"\b(HE\s+(?:shells?|spam|dpm|farming|salvos?|fire|rounds?)|high[- ]explosive)\b",
    re.I,
)


def _has_affirmative(text: str, pat: re.Pattern[str], lang: str) -> bool:
    neg = _NEG_ZH if lang == "zh" else _NEG_EN
    for m in pat.finditer(text):
        window = text[max(0, m.start() - 20) : m.start()]
        if not neg.search(window):
            return True
    return False


def _has_offensive_claim(text: str, pat: re.Pattern[str], lang: str) -> bool:
    """Detect affirmative offensive weapon/fire claims while allowing negation and passive damage-taken prose."""
    neg = _NEG_ZH if lang == "zh" else _NEG_EN
    passive_pre = _PASSIVE_ZH if lang == "zh" else _PASSIVE_EN
    passive_post = _PASSIVE_FOLLOW_ZH if lang == "zh" else _PASSIVE_FOLLOW_EN
    for m in pat.finditer(text):
        pre = text[max(0, m.start() - 20) : m.start()]
        # Restrict passive/negation checks to the same clause so an earlier clause never masks this one.
        clause_pre = _CLAUSE_SPLIT.split(pre)[-1]
        post = text[m.end() : min(len(text), m.end() + 20)]
        clause_post = _CLAUSE_SPLIT.split(post)[0]
        if neg.search(clause_pre):
            continue
        # "被你烧" / "burned by you" is explicitly offensive even though it uses passive grammar.
        if lang == "zh":
            if _BY_YOU_ZH.search(clause_pre):
                return True
        elif _BY_YOU_EN.search(clause_post):
            return True
        if passive_pre.search(clause_pre) or passive_post.search(clause_post):
            continue
        return True
    return False


def _evidence_weapons_absence(evidence: list[dict[str, Any]]) -> tuple[bool, bool]:
    """Return `(no_fire_dealt, no_he_dealt)` when replay offense weapons prove zero fire / zero HE dealt."""
    offense = next((e for e in evidence if e.get("kind") == "offense_total"), None)
    if not isinstance(offense, dict):
        return False, False
    weapons = offense.get("weapons")
    if not isinstance(weapons, dict) or not weapons:
        return False, False
    has_fire = (float(weapons.get("fire") or 0) > 0) or (int(offense.get("fires_set") or 0) > 0)
    has_he = float(weapons.get("he") or 0) > 0
    for ev in evidence:
        if ev.get("kind") != "victim":
            continue
        v_wpns = ev.get("weapons") or []
        if "fire" in v_wpns or int(ev.get("fires") or 0) > 0:
            has_fire = True
        if "he" in v_wpns:
            has_he = True
    return (not has_fire), (not has_he)


_HEADLINE_SPLIT_RE = re.compile(r"\s*[,，、;；]\s*|\s+")
_HEADLINE_TRAIL_RE = re.compile(r"[。．.!！?？~～…]+$")


def _normalize_headline(headline: str, lang: str) -> str:
    """Coerce the headline toward the fixed "clause，clause" format without rejecting the review.

    Drops trailing sentence punctuation and, for Chinese, joins a two-part headline split by an ASCII
    comma / enumeration comma / semicolon / space with a single full-width comma.
    """
    h = _HEADLINE_TRAIL_RE.sub("", headline.strip())
    if lang != "zh":
        return h
    parts = [p for p in _HEADLINE_SPLIT_RE.split(h) if p]
    return "，".join(parts) if len(parts) == 2 else h


def validate_llm_summary(
    raw: dict[str, Any],
    fact_sheet: dict[str, Any],
) -> tuple[dict[str, Any] | None, list[str]]:
    """6-check deterministic Evidence-Ref Grounding Gate.

    Returns `(sanitized_summary, [])` on pass, or `(None, reasons)` on rejection.
    """
    reasons: list[str] = []
    if not isinstance(raw, dict):
        return None, ["not_a_dict"]

    lang = str(fact_sheet.get("lang") or "zh")
    data_tier = str(fact_sheet.get("data_tier") or "wg_api_exact")
    evidence = fact_sheet.get("evidence") or []
    valid_ids = {str(e.get("id")) for e in evidence if e.get("id")}
    evidence_kinds = {str(e.get("kind")) for e in evidence}

    # 1. Schema & bounds + sanitization
    headline = _normalize_headline(_sanitize_text(str(raw.get("headline") or "")), str(fact_sheet.get("lang") or "zh"))
    summary = _sanitize_text(str(raw.get("summary") or ""))
    tone = str(raw.get("tone") or "")
    claims_raw = raw.get("claims")

    if not (4 <= len(headline) <= 90):
        reasons.append("headline_bounds")
    if not (8 <= len(summary) <= 400):
        reasons.append("summary_bounds")
    # Narrative, not a scoreboard: the summary may carry at most one story number (e.g. "5 杀").
    if _count_quantities(summary) > MAX_SUMMARY_QUANTITIES:
        reasons.append("summary_stat_dump")
    if _count_quantities(headline) > 0:
        reasons.append("headline_stat")
    if tone not in ("positive", "neutral", "negative"):
        reasons.append("invalid_tone")

    # role_fit (pre-v3.2) is no longer requested or shown; ignored if a cached reply still has it.

    # 2. Evidence Reference Check + per-claim timestamp & numeric grounding
    ev_by_id = {str(e.get("id")): e for e in evidence if e.get("id")}
    claims: list[dict[str, Any]] = []
    if not isinstance(claims_raw, list) or not (1 <= len(claims_raw) <= 3):
        reasons.append("invalid_claims_count")
    else:
        for c in claims_raw:
            if not isinstance(c, dict):
                reasons.append("invalid_claim_item")
                continue
            ctext = _sanitize_text(str(c.get("text") or ""))
            refs = c.get("fact_refs")
            if not ctext or not isinstance(refs, list) or not refs:
                reasons.append("empty_claim_or_refs")
                continue
            ref_strs = [str(r) for r in refs]
            bad_refs = [r for r in ref_strs if r not in valid_ids]
            if bad_refs:
                reasons.append(f"unknown_fact_refs:{','.join(bad_refs)}")
            else:
                cited_evs = [ev_by_id[r] for r in ref_strs]
                cited_times = _cited_times_sec(cited_evs)
                if _TIMESTAMP_RE.search(ctext):
                    if not cited_times:
                        reasons.append("claim_hallucinated_timestamp")
                    elif not _claim_times_match(ctext, cited_times):
                        reasons.append("claim_timestamp_mismatch")
                cited_nums = _extract_numeric_values(cited_evs)
                for q in _extract_claim_large_quantities(ctext):
                    if cited_nums and not any(
                        abs(q - n) <= max(500.0, abs(n) * 0.15) for n in cited_nums
                    ):
                        reasons.append(f"claim_ungrounded_number:{int(q)}")
            claims.append({"text": ctext, "fact_refs": ref_strs})

    full_text = " ".join([headline, summary, *(c["text"] for c in claims)])

    # 3. Time-window & pursuit attribution honesty check
    # Visible prose narrates with phase words only; exact clock times may appear in claims (fact-checked above).
    if _TIMESTAMP_RE.search(" ".join([headline, summary])):
        reasons.append("prose_timestamp")
    if data_tier in ("wg_api_exact", "wg_api_diluted", "replay_results"):
        # Only allow timestamps if death/kill_t_sec exists in replay_results, never on wg_api
        has_time_ev = any(
            any(k in e for k in ("at_sec", "start_sec", "start_ms", "kill_t_sec")) for e in evidence
        )
        if not has_time_ev and _TIMESTAMP_RE.search(full_text):
            reasons.append("hallucinated_timestamp")

    if "pursuit_direction" not in evidence_kinds:
        pat = _PURSUIT_ZH if lang == "zh" else _PURSUIT_EN
        if _has_affirmative(full_text, pat, lang):
            reasons.append("hallucinated_pursuit")

    # 4. Negation-aware capability & unknown-slot lexicon check
    ship_prof = fact_sheet.get("ship_profile") or {}
    anti = set(str(x) for x in (ship_prof.get("anti_capabilities") or []))
    unknown = set(str(x) for x in (ship_prof.get("unknown_slots") or []))
    forbid_smoke = (
        "no_smoke" in anti
        or "no_smoke_equipped" in anti
        or any("smoke" in u for u in unknown)
    )
    if forbid_smoke:
        pat = re.compile(r"(拉烟|烟雾|发烟)") if lang == "zh" else re.compile(r"\b(smoke|smokescreen)\b", re.I)
        if _has_affirmative(full_text, pat, lang):
            reasons.append("anti_cap_smoke")

    fire_pat = _OFFENSIVE_FIRE_ZH if lang == "zh" else _OFFENSIVE_FIRE_EN
    he_pat = _OFFENSIVE_HE_ZH if lang == "zh" else _OFFENSIVE_HE_EN
    if "no_he_shells" in anti and (
        _has_offensive_claim(full_text, fire_pat, lang) or _has_offensive_claim(full_text, he_pat, lang)
    ):
        reasons.append("anti_cap_he")

    # 4b. Replay weapon-evidence check: even for unlisted or HE-capable ships, never claim fire/roast/HE
    # damage when the replay's damage breakdown proves zero fire / zero HE was dealt (e.g. pure SAP/AP).
    no_fire_dealt, no_he_dealt = _evidence_weapons_absence(evidence)
    if no_fire_dealt and "anti_cap_he" not in reasons and _has_offensive_claim(full_text, fire_pat, lang):
        reasons.append("ungrounded_fire_claim")
    if no_he_dealt and "anti_cap_he" not in reasons and _has_offensive_claim(full_text, he_pat, lang):
        reasons.append("ungrounded_he_claim")

    if "no_torpedoes" in anti:
        pat = re.compile(r"(用鱼雷|发射鱼雷|雷击敌)") if lang == "zh" else re.compile(r"\b(your torp|launch torp|torpedo strike)\b", re.I)
        if _has_affirmative(full_text, pat, lang):
            reasons.append("anti_cap_torp_dealt")

    forbid_radar = "no_radar" in anti or "no_radar_equipped" in anti or any("radar" in u for u in unknown)
    if forbid_radar:
        pat = re.compile(r"(雷达)") if lang == "zh" else re.compile(r"\bradar\b", re.I)
        if _has_affirmative(full_text, pat, lang):
            reasons.append("anti_cap_radar")

    if "no_heal" in anti:
        pat = re.compile(r"(大保健|回血|维修小组)") if lang == "zh" else re.compile(r"\b(repair party|superheal)\b", re.I)
        if _has_affirmative(full_text, pat, lang):
            reasons.append("anti_cap_heal")

    # 4b. Timeline order: "finally / at the end" must not be attached to a kill that wasn't late.
    reasons.extend(_timeline_order_issues(f"{headline} {summary}", evidence, lang))

    # 5. Tone consistency vs rating_0_10
    rating = (fact_sheet.get("subject") or {}).get("rating_0_10")
    if isinstance(rating, (int, float)):
        if rating >= 7.5 and tone == "negative":
            reasons.append("tone_mismatch_high_rating")
        elif rating <= 3.0 and tone == "positive":
            reasons.append("tone_mismatch_low_rating")

    if reasons:
        return None, reasons

    return {
        "headline": headline,
        "summary": summary,
        "claims": claims,
        "tone": tone,
    }, []


class LLMSummaryService:
    """Async OpenAI-compatible / LiteLLM summary synthesizer with circuit breaker & battle-scoped dedup."""

    def __init__(
        self,
        *,
        enabled: bool,
        base_url: str,
        api_key: str,
        model: str,
        timeout_seconds: float = 180.0,
        max_concurrency: int = 1,
        temperature: float = 0.6,
        reasoning_effort: str = "default",
        max_tokens: int = 1800,
        deployment_scope: str = AI_SUMMARY_SCOPE,
        job_deadline_seconds: int = 600,
    ) -> None:
        self.enabled = bool(enabled and base_url and api_key and model)
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.timeout_seconds = float(timeout_seconds)
        self.temperature = float(temperature)
        self.reasoning_effort = str(reasoning_effort or "default").strip().lower()
        self.max_tokens = int(max_tokens)
        self.deployment_scope = str(deployment_scope or AI_SUMMARY_SCOPE)
        # Hard wall-clock budget for a queued review (queue wait + retries + LLM call); the pending row
        # never outlives it, and the desktop client polls at least this long.
        self.job_deadline_seconds = max(self.execution_lease_seconds() + 240, int(job_deadline_seconds))
        self._sem = asyncio.Semaphore(max(1, int(max_concurrency)))
        self._client: httpx.AsyncClient | None = None
        self._consecutive_failures = 0
        self._circuit_open_until = 0.0

    def _get_client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(
                timeout=httpx.Timeout(self.timeout_seconds, connect=10.0),
                follow_redirects=False,
            )
        return self._client

    async def aclose(self) -> None:
        if self._client is not None and not self._client.is_closed:
            await self._client.aclose()
            self._client = None

    def is_circuit_open(self) -> bool:
        return time.monotonic() < self._circuit_open_until

    def _record_success(self) -> None:
        self._consecutive_failures = 0
        self._circuit_open_until = 0.0

    def _record_failure(self) -> None:
        self._consecutive_failures += 1
        if self._consecutive_failures >= 3:
            self._circuit_open_until = time.monotonic() + 60.0
            logger.warning("LLM summary circuit breaker opened for 60s after {} failures", self._consecutive_failures)

    async def synthesize(
        self,
        fact_sheet: dict[str, Any],
        profile: ResolvedShipProfile,
        on_acquire: Any | None = None,
        raise_transient: bool = False,
    ) -> tuple[dict[str, Any] | None, str]:
        """Return `(summary_dict, generator_kind)` where kind is `'llm'`, `'deterministic_v2'` (actual failure), or `'unavailable'` (skipped).

        `on_acquire` (async, -> bool) runs once LLM capacity is acquired; False aborts as unavailable
        (e.g. the caller's lease was lost while queued).

        `raise_transient=True` (queue worker) raises `TransientLLMError` for retryable upstream failures
        instead of returning the deterministic fallback, so the job can be retried within its deadline.
        """
        if not self.enabled or fact_sheet.get("data_tier") == "wg_api_diluted":
            return None, "unavailable"
        if self.is_circuit_open():
            if raise_transient:
                raise TransientLLMError("circuit_open")
            return None, "unavailable"

        lang = str(fact_sheet.get("lang") or "zh")
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": build_llm_messages(fact_sheet, lang),
            "temperature": self.temperature,
            "max_tokens": self.max_tokens,
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": "postgame_summary_v2",
                    "strict": True,
                    "schema": POSTGAME_SUMMARY_JSON_SCHEMA,
                },
            },
        }
        if self.reasoning_effort and self.reasoning_effort != "default":
            payload["reasoning_effort"] = self.reasoning_effort

        async with self._sem:
            if self.is_circuit_open():
                if raise_transient:
                    raise TransientLLMError("circuit_open")
                return None, "unavailable"
            if on_acquire is not None and not await on_acquire():
                return None, "unavailable"
            try:
                client = self._get_client()

                async def _do_stream() -> tuple[int, bytes]:
                    async with client.stream(
                        "POST",
                        f"{self.base_url}/chat/completions",
                        json=payload,
                        headers={
                            "Authorization": f"Bearer {self.api_key}",
                            "Content-Type": "application/json",
                        },
                    ) as resp:
                        buf = bytearray()
                        async for chunk in resp.aiter_bytes():
                            buf.extend(chunk)
                            if len(buf) > MAX_LLM_RESPONSE_BYTES:
                                raise ValueError("llm_response_too_large")
                        return resp.status_code, bytes(buf)

                status_code, raw_bytes = await asyncio.wait_for(_do_stream(), timeout=self.timeout_seconds)
                if status_code in (429, 500, 502, 503, 504):
                    logger.warning("LLM summary upstream HTTP {}", status_code)
                    self._record_failure()
                    if raise_transient:
                        raise TransientLLMError(f"http_{status_code}")
                    return build_deterministic_summary_v2(fact_sheet, profile), "deterministic_v2"
                if status_code >= 400:
                    logger.warning("LLM summary HTTP {}: {}", status_code, raw_bytes[:200].decode("utf-8", "replace"))
                    self._record_failure()
                    return build_deterministic_summary_v2(fact_sheet, profile), "deterministic_v2"

                body = json.loads(raw_bytes.decode("utf-8"))
                choices = body.get("choices") if isinstance(body, dict) else None
                choice = choices[0] if isinstance(choices, list) and choices and isinstance(choices[0], dict) else {}
                finish_reason = choice.get("finish_reason")
                msg = choice.get("message") if isinstance(choice.get("message"), dict) else {}
                content = msg.get("content") or ""
                if finish_reason != "stop" or not isinstance(content, str) or not content:
                    logger.warning("LLM summary incomplete (finish_reason={})", finish_reason)
                    self._record_failure()
                    return build_deterministic_summary_v2(fact_sheet, profile), "deterministic_v2"

                parsed = parse_llm_json(content)
                validated, issues = validate_llm_summary(parsed, fact_sheet)
                if validated is None:
                    logger.warning("LLM summary rejected by grounding gate: {}", issues)
                    return build_deterministic_summary_v2(fact_sheet, profile), "deterministic_v2"

                self._record_success()
                return validated, "llm"
            except TransientLLMError:
                raise
            except (httpx.HTTPError, TimeoutError) as exc:
                logger.warning("LLM summary call failed ({}): {}", type(exc).__name__, exc)
                self._record_failure()
                if raise_transient:
                    raise TransientLLMError(type(exc).__name__) from exc
                return build_deterministic_summary_v2(fact_sheet, profile), "deterministic_v2"
            except (ValueError, KeyError, TypeError) as exc:
                logger.warning("LLM summary call failed ({}): {}", type(exc).__name__, exc)
                self._record_failure()
                return build_deterministic_summary_v2(fact_sheet, profile), "deterministic_v2"

    async def generate_and_cache(
        self,
        *,
        accounts_repo: Any,
        battle_key: str,
        subject_account_db_id: int,
        fact_sheet: dict[str, Any],
        profile: ResolvedShipProfile,
        input_revision: str,
        events: Any | None = None,
        realm: str | None = None,
        correlation_key: str | None = None,
        forced_lease_token: str | None = None,
    ) -> dict[str, Any]:
        """Battle-scoped deduplicated generation: 1 LLM call per (battle_key, subject, lang, input_revision).

        `forced_lease_token` is an admin regenerate whose lease the caller already claimed with
        `claim_ai_summary_job(force=True)`; on any non-LLM outcome the previous summary is restored.
        """
        lang = str(fact_sheet.get("lang") or "zh")
        if forced_lease_token is not None:
            return await self._regenerate_forced(
                accounts_repo=accounts_repo,
                battle_key=battle_key,
                subject_account_db_id=subject_account_db_id,
                fact_sheet=fact_sheet,
                profile=profile,
                input_revision=input_revision,
                events=events,
                realm=realm,
                correlation_key=correlation_key,
                lease_token=forced_lease_token,
            )
        if not self.enabled or fact_sheet.get("data_tier") == "wg_api_diluted" or self.is_circuit_open():
            return {
                "status": "unavailable",
                "generator_kind": "none",
                "model_id": self.model if self.enabled else "",
                "input_revision": input_revision,
                "summary": None,
            }
        model_id = self.model
        lease_token = uuid.uuid4().hex

        claimed, existing = await asyncio.to_thread(
            accounts_repo.claim_ai_summary_job,
            deployment_scope=self.deployment_scope,
            battle_key=battle_key,
            subject_account_db_id=subject_account_db_id,
            lang=lang,
            input_revision=input_revision,
            model_id=model_id,
            prompt_version=PROMPT_VERSION,
            schema_version=FACT_SHEET_SCHEMA_VERSION,
            lease_token=lease_token,
            lease_ttl_seconds=int(self.timeout_seconds) + 30,
        )
        if not claimed:
            if (
                existing
                and existing.get("status") == "ready"
                and existing.get("generator_kind") == "llm"
                and existing.get("summary")
            ):
                return {
                    "status": "ready",
                    "generator_kind": "llm",
                    "model_id": model_id,
                    "input_revision": input_revision,
                    "summary": existing["summary"],
                }
            ex_status = (existing or {}).get("status") or "pending"
            if ex_status == "failed_cooldown":
                return {
                    "status": "failed_cooldown",
                    "generator_kind": "deterministic_v2",
                    "model_id": "deterministic_v2",
                    "input_revision": input_revision,
                    "summary": build_deterministic_summary_v2(fact_sheet, profile),
                }
            # Another squadmate/client is currently generating: stay pending without returning non-LLM feedback
            return {
                "status": "pending",
                "generator_kind": "none",
                "model_id": model_id,
                "input_revision": input_revision,
                "summary": None,
            }

        summary, kind = await self.synthesize(fact_sheet, profile)
        if kind == "unavailable" or summary is None:
            await asyncio.to_thread(
                accounts_repo.release_ai_summary_lease,
                deployment_scope=self.deployment_scope,
                battle_key=battle_key,
                subject_account_db_id=subject_account_db_id,
                lang=lang,
                input_revision=input_revision,
                model_id=model_id,
                prompt_version=PROMPT_VERSION,
                schema_version=FACT_SHEET_SCHEMA_VERSION,
                lease_token=lease_token,
            )
            return {
                "status": "unavailable",
                "generator_kind": "none",
                "model_id": model_id,
                "input_revision": input_revision,
                "summary": None,
            }
        if kind == "llm":
            published = await asyncio.to_thread(
                accounts_repo.publish_ai_summary,
                deployment_scope=self.deployment_scope,
                battle_key=battle_key,
                subject_account_db_id=subject_account_db_id,
                lang=lang,
                input_revision=input_revision,
                model_id=model_id,
                prompt_version=PROMPT_VERSION,
                schema_version=FACT_SHEET_SCHEMA_VERSION,
                lease_token=lease_token,
                generator_kind=kind,
                summary=summary,
            )
            if published and events is not None and realm and correlation_key:
                owner_matches = await asyncio.to_thread(
                    accounts_repo.list_owner_matches_by_correlation, realm, correlation_key
                )
                for om in owner_matches:
                    events.publish_to_account(
                        om["owner_account_id"],
                        {
                            "type": "radar.summary_ready",
                            "match_id": om["match_id"],
                            "account_db_id": subject_account_db_id,
                            "lang": lang,
                            "input_revision": input_revision,
                            "status": "ready",
                            "generator_kind": kind,
                        },
                    )
            return {
                "status": "ready",
                "generator_kind": kind,
                "model_id": model_id,
                "input_revision": input_revision,
                "summary": summary,
            }

        # Transient LLM failure: record short cooldown and return deterministic fallback only on failure
        cooled = await asyncio.to_thread(
            accounts_repo.fail_ai_summary_cooldown,
            deployment_scope=self.deployment_scope,
            battle_key=battle_key,
            subject_account_db_id=subject_account_db_id,
            lang=lang,
            input_revision=input_revision,
            model_id=model_id,
            prompt_version=PROMPT_VERSION,
            schema_version=FACT_SHEET_SCHEMA_VERSION,
            lease_token=lease_token,
            cooldown_seconds=60,
        )
        if cooled and events is not None and realm and correlation_key:
            owner_matches = await asyncio.to_thread(
                accounts_repo.list_owner_matches_by_correlation, realm, correlation_key
            )
            for om in owner_matches:
                events.publish_to_account(
                    om["owner_account_id"],
                    {
                        "type": "radar.summary_ready",
                        "match_id": om["match_id"],
                        "account_db_id": subject_account_db_id,
                        "lang": lang,
                        "input_revision": input_revision,
                        "status": "failed_cooldown",
                        "generator_kind": "deterministic_v2",
                    },
                )
        return {
            "status": "failed_cooldown",
            "generator_kind": "deterministic_v2",
            "model_id": "deterministic_v2",
            "input_revision": input_revision,
            "summary": summary,
        }

    def forced_lease_ttl_seconds(self) -> int:
        """Admin regenerate lease: covers one queued call ahead of it on the semaphore plus its own."""
        return int(self.timeout_seconds) * 2 + 30

    def _job_key(self, battle_key: str, subject_account_db_id: int, lang: str, input_revision: str) -> dict[str, Any]:
        return {
            "deployment_scope": self.deployment_scope,
            "battle_key": battle_key,
            "subject_account_db_id": subject_account_db_id,
            "lang": lang,
            "input_revision": input_revision,
            "model_id": self.model,
            "prompt_version": PROMPT_VERSION,
            "schema_version": FACT_SHEET_SCHEMA_VERSION,
        }

    async def _notify(
        self,
        accounts_repo: Any,
        events: Any | None,
        realm: str | None,
        correlation_key: str | None,
        payload: dict[str, Any],
    ) -> None:
        if events is None or not realm or not correlation_key:
            return
        owner_matches = await asyncio.to_thread(accounts_repo.list_owner_matches_by_correlation, realm, correlation_key)
        for om in owner_matches:
            events.publish_to_account(
                om["owner_account_id"], {"type": "radar.summary_ready", "match_id": om["match_id"], **payload}
            )

    async def _regenerate_forced(
        self,
        *,
        accounts_repo: Any,
        battle_key: str,
        subject_account_db_id: int,
        fact_sheet: dict[str, Any],
        profile: ResolvedShipProfile,
        input_revision: str,
        events: Any | None,
        realm: str | None,
        correlation_key: str | None,
        lease_token: str,
    ) -> dict[str, Any]:
        lang = str(fact_sheet.get("lang") or "zh")
        key = self._job_key(battle_key, subject_account_db_id, lang, input_revision)
        base_evt = {"account_db_id": subject_account_db_id, "lang": lang, "input_revision": input_revision}
        async def _renew() -> bool:
            # Queue time on the semaphore must not expire the lease: re-arm it for this one call.
            return bool(
                await asyncio.to_thread(
                    accounts_repo.renew_ai_summary_lease,
                    **key,
                    lease_token=lease_token,
                    lease_ttl_seconds=int(self.timeout_seconds) + 30,
                )
            )

        summary, kind = await self.synthesize(fact_sheet, profile, on_acquire=_renew)
        if kind == "llm" and summary is not None:
            published = await asyncio.to_thread(
                accounts_repo.publish_ai_summary, **key, lease_token=lease_token, generator_kind=kind, summary=summary
            )
            if published:
                await self._notify(
                    accounts_repo, events, realm, correlation_key,
                    {**base_evt, "status": "ready", "generator_kind": "llm"},
                )
                return {"status": "ready", "generator_kind": "llm", "model_id": self.model,
                        "input_revision": input_revision, "summary": summary}
            return {"status": "stale", "generator_kind": "none", "model_id": self.model,
                    "input_revision": input_revision, "summary": None}

        # Regenerate failed or was skipped: put the previous LLM summary back when there was one.
        restored = await asyncio.to_thread(accounts_repo.restore_ai_summary_ready, **key, lease_token=lease_token)
        if restored:
            await self._notify(
                accounts_repo, events, realm, correlation_key,
                {**base_evt, "status": "ready", "generator_kind": "llm"},
            )
            return {"status": "restored", "generator_kind": "llm", "model_id": self.model,
                    "input_revision": input_revision, "summary": None}
        stale = {"status": "stale", "generator_kind": "none", "model_id": self.model,
                 "input_revision": input_revision, "summary": None}
        if kind == "unavailable" or summary is None:
            released = await asyncio.to_thread(accounts_repo.release_ai_summary_lease, **key, lease_token=lease_token)
            if not released:
                return stale
            await self._notify(
                accounts_repo, events, realm, correlation_key,
                {**base_evt, "status": "unavailable", "generator_kind": "none"},
            )
            return {"status": "unavailable", "generator_kind": "none", "model_id": self.model,
                    "input_revision": input_revision, "summary": None}
        cooled = await asyncio.to_thread(
            accounts_repo.fail_ai_summary_cooldown, **key, lease_token=lease_token, cooldown_seconds=60
        )
        if not cooled:
            return stale
        await self._notify(
            accounts_repo, events, realm, correlation_key,
            {**base_evt, "status": "failed_cooldown", "generator_kind": "deterministic_v2"},
        )
        return {"status": "failed_cooldown", "generator_kind": "deterministic_v2", "model_id": "deterministic_v2",
                "input_revision": input_revision, "summary": summary}

    # ---- Durable queue jobs (`wows_ai_summary`) -------------------------------------------------

    def execution_lease_seconds(self) -> int:
        """DB lease one delivery holds (re-armed on acquiring LLM capacity).

        Covers a full LLM call plus the worst-case honker redelivery delay after a crash (queue
        visibility: 120s at claim, then 60s per heartbeat), so a redelivery normally finds it live.
        """
        return max(int(self.timeout_seconds) + 90, 150)

    def build_job_payload(
        self,
        *,
        battle_key: str,
        subject_account_db_id: int,
        lang: str,
        input_revision: str,
        fact_sheet: dict[str, Any],
        profile: ResolvedShipProfile,
        realm: str,
        correlation_key: str,
        request_token: str,
        deadline_at: int,
        forced: bool,
    ) -> dict[str, Any]:
        """Self-contained job: carries the complete row key so any build/replica targets the same row."""
        return {
            "type": AI_JOB_TYPE,
            "v": AI_JOB_PAYLOAD_VERSION,
            "key": self._job_key(battle_key, subject_account_db_id, lang, input_revision),
            "request_token": request_token,
            "deadline_at": int(deadline_at),
            "forced": bool(forced),
            "realm": realm,
            "correlation_key": correlation_key,
            "fact_sheet": fact_sheet,
            "profile": dataclasses.asdict(profile),
        }

    def _accepts_job_key(self, key: dict[str, Any]) -> bool:
        return (
            self.enabled
            and key.get("deployment_scope") == self.deployment_scope
            and key.get("model_id") == self.model
            and key.get("prompt_version") == PROMPT_VERSION
            and int(key.get("schema_version") or -1) == FACT_SHEET_SCHEMA_VERSION
        )

    async def run_queued_job(
        self,
        payload: dict[str, Any],
        *,
        accounts_repo: Any,
        events: Any | None = None,
        attempt: int = 1,
        max_attempts: int = 1,
    ) -> tuple[str, int]:
        """Execute one delivery of a durable AI summary job.

        Returns `("ack", 0)` when the job is finished (published, settled, superseded or expired) and
        `("retry", delay_s)` after a transient upstream failure that still fits the request deadline.
        The `match_ai_summaries` row is the source of truth; every write is fenced on this delivery's
        execution token, so a stale or concurrent delivery can never overwrite a newer result.
        """
        if payload.get("type") != AI_JOB_TYPE or int(payload.get("v") or 0) != AI_JOB_PAYLOAD_VERSION:
            logger.warning("Dropping AI summary job with unknown payload (type={}, v={})",
                           payload.get("type"), payload.get("v"))
            return "ack", 0
        key = dict(payload["key"])
        request_token = str(payload["request_token"])
        deadline_at = int(payload["deadline_at"])
        exec_token = f"{request_token}:{uuid.uuid4().hex[:12]}"
        took = await asyncio.to_thread(
            accounts_repo.takeover_ai_summary_lease,
            **key,
            request_token=request_token,
            exec_token=exec_token,
            lease_ttl_seconds=self.execution_lease_seconds(),
            deadline_at=deadline_at,
        )
        if took == "gone":
            # Already published / settled by an earlier delivery, or re-claimed by a newer request.
            return "ack", 0

        lang = str(key["lang"])
        subject = int(key["subject_account_db_id"])
        realm = str(payload.get("realm") or "") or None
        corr = str(payload.get("correlation_key") or "") or None
        base_evt = {"account_db_id": subject, "lang": lang, "input_revision": key["input_revision"]}

        if took == "late":
            # Not enough time left for a full call: settle now so clients stop seeing "pending".
            logger.warning("AI summary job past its deadline; settling without a new review")
            await self._settle_without_summary(accounts_repo, events, key, exec_token, realm, corr, base_evt, None)
            return "ack", 0

        if not self._accepts_job_key(key):
            # Built for another model / prompt / schema (mixed rollout) or the LLM is off here: give the
            # request back so the next click from an up-to-date replica can claim it again.
            logger.warning("AI summary job key not served by this worker ({}); releasing", key)
            await self._settle_without_summary(accounts_repo, events, key, exec_token, realm, corr, base_evt, None)
            return "ack", 0

        fact_sheet = payload["fact_sheet"]
        prof = dict(payload["profile"])
        for f in ("equipped_capabilities", "anti_capabilities", "unknown_slots"):
            prof[f] = tuple(prof.get(f) or ())
        profile = ResolvedShipProfile(**prof)

        async def _renew() -> bool:
            return bool(
                await asyncio.to_thread(
                    accounts_repo.renew_ai_summary_lease,
                    **key,
                    lease_token=exec_token,
                    lease_ttl_seconds=self.execution_lease_seconds(),
                )
            )

        try:
            summary, kind = await self.synthesize(fact_sheet, profile, on_acquire=_renew, raise_transient=True)
        except TransientLLMError as exc:
            delay = 20 if str(exc) != "circuit_open" else 60
            fits = int(time.time()) + delay + self.execution_lease_seconds() <= deadline_at
            if attempt < max_attempts and fits:
                # Keep the row pending across the retry delay; the next delivery takes over the lease.
                kept = await asyncio.to_thread(
                    accounts_repo.renew_ai_summary_lease,
                    **key,
                    lease_token=exec_token,
                    lease_ttl_seconds=delay + self.execution_lease_seconds(),
                )
                if kept:
                    logger.info("AI summary job transient failure ({}); retrying in {}s", exc, delay)
                    return "retry", delay
                return "ack", 0
            summary = build_deterministic_summary_v2(fact_sheet, profile)
            kind = "deterministic_v2"

        if kind == "llm" and summary is not None:
            published = await asyncio.to_thread(
                accounts_repo.publish_ai_summary, **key, lease_token=exec_token, generator_kind=kind, summary=summary
            )
            if published:
                await self._notify(accounts_repo, events, realm, corr, {**base_evt, "status": "ready", "generator_kind": "llm"})
            return "ack", 0
        await self._settle_without_summary(
            accounts_repo, events, key, exec_token, realm, corr, base_evt,
            summary if kind == "deterministic_v2" else None,
        )
        return "ack", 0

    async def _settle_without_summary(
        self,
        accounts_repo: Any,
        events: Any | None,
        key: dict[str, Any],
        exec_token: str,
        realm: str | None,
        corr: str | None,
        base_evt: dict[str, Any],
        fallback: dict[str, Any] | None,
    ) -> None:
        """No new LLM review: restore a kept one, else drop the request (skipped) or record a cooldown (failed)."""
        if await asyncio.to_thread(accounts_repo.restore_ai_summary_ready, **key, lease_token=exec_token):
            await self._notify(accounts_repo, events, realm, corr, {**base_evt, "status": "ready", "generator_kind": "llm"})
            return
        if fallback is None:
            if await asyncio.to_thread(accounts_repo.release_ai_summary_lease, **key, lease_token=exec_token):
                await self._notify(
                    accounts_repo, events, realm, corr, {**base_evt, "status": "unavailable", "generator_kind": "none"}
                )
            return
        if await asyncio.to_thread(
            accounts_repo.fail_ai_summary_cooldown, **key, lease_token=exec_token, cooldown_seconds=60
        ):
            await self._notify(
                accounts_repo, events, realm, corr,
                {**base_evt, "status": "failed_cooldown", "generator_kind": "deterministic_v2"},
            )
