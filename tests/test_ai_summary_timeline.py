"""The AI summary must follow the real battle order: kill times from the replay kill feed."""

from __future__ import annotations

from typing import Any

from wows_bot.db.repository import ShipMeta
from wows_bot.services.llm_summary import validate_llm_summary
from wows_bot.services.postgame_analyzer import battle_phase, build_match_fact_sheet

ME = 1001


def _ship(sid: int, zh: str, en: str, cls: str = "Cruiser") -> ShipMeta:
    return ShipMeta(
        ship_id=sid, name_en=en, name_zh=zh, tier=9, ship_type=cls, nation="x",
        is_premium=False, is_special=False, icon_small="", icon_medium="", icon_large="",
    )


SHIPS = {1: _ship(1, "吾妻", "Azuma"), 2: _ship(2, "得梅因", "Des Moines"), 3: _ship(3, "托尔", "Thor", "Battleship"),
         4: _ship(4, "埃塞克斯", "Essex", "AirCarrier")}


def _replay() -> dict[str, Any]:
    def row(acc: int, ship: int, team: int, **kw: Any) -> dict[str, Any]:
        return {"account_db_id": acc, "vehicle_id": acc, "name": f"p{acc}", "ship_id": ship, "team_id": team,
                "damage": 0, "frags": 0, "survived": True, "life_time_sec": 866, **kw}

    return {
        "arena_unique_id": 7, "duration_sec": 866, "winner_team_id": 0,
        "battle_context": {"game_mode": 7, "finish_reason": "SCORE_EXCESS"},
        "uploader_account_db_id": ME,
        "players": [
            row(ME, 1, 0, damage=151000, frags=1, max_health=50000, damage_received=111000),
            row(2002, 2, 1, survived=False, life_time_sec=434),
            row(2003, 3, 1, survived=False, life_time_sec=800),
            row(2004, 4, 1),
        ],
        "perspectives": {str(ME): {"interactions_dealt": {str(ME): [
            {"target_veh_id": 2003, "damage_total": 45000, "damage_by_type": {"he": 30000, "fire": 15000}, "killed": False},
            {"target_veh_id": 2002, "damage_total": 29000, "damage_by_type": {"ap": 29000}, "killed": True},
            {"target_veh_id": 2004, "damage_total": 0, "damage_by_type": {}, "killed": False},
        ]}}},
        "kill_feed": [
            {"t": 434, "victim_account_db_id": 2002, "victim_veh_id": 2002, "killer_db_id": ME, "weapon": "ARTILLERY"},
            {"t": 800, "victim_account_db_id": 2003, "victim_veh_id": 2003, "killer_db_id": 9, "weapon": "ARTILLERY"},
        ],
        "team_alive_curve": [{"t": 0, "teams": {"0": 12, "1": 12}}, {"t": 434, "teams": {"0": 9, "1": 8}},
                             {"t": 800, "teams": {"0": 7, "1": 1}}],
    }


def _fs(lang: str = "zh") -> dict[str, Any]:
    fs, *_ = build_match_fact_sheet(
        match_doc={"id": "m", "realm": "na", "correlation_key": "c", "match_group": "pvp", "outcome": "win"},
        player_view={"account_id": ME, "ship_id": 1, "is_self": True, "actual_rating": 9.7, "post_status": "exact"},
        replay_results=_replay(), timeline_row=None, ships_meta=SHIPS, lang=lang,
    )
    return fs


def test_phase_thirds() -> None:
    assert battle_phase(100, 866, "zh") == "前期"
    assert battle_phase(434, 866, "zh") == "中期"
    assert battle_phase(800, 866, "en") == "late"
    assert battle_phase(None, 866, "zh") is None


def test_victims_carry_kill_time_and_arc_is_chronological() -> None:
    ev = _fs()["evidence"]
    victims = {e["ship"]: e for e in ev if e["kind"] == "victim"}
    assert victims["得梅因"]["kill_t_sec"] == 434 and victims["得梅因"]["kill_phase"] == "中期"
    assert "kill_t_sec" not in victims["托尔"]
    assert "埃塞克斯" not in victims  # zero-damage spotting-only edge dropped
    arc = next(e for e in ev if e["kind"] == "battle_arc")["events"]
    assert [a["event"] for a in arc] == ["you_sank", "battle_end"]
    assert arc[0]["ship"] == "得梅因" and arc[0]["team_alive_after"] == 9 and arc[0]["enemy_alive_after"] == 8
    assert arc[-1]["outcome"] == "win" and arc[-1]["you_survived"] is True


def _reply(summary: str, headline: str = "防空烤鸡打穿全场") -> dict[str, Any]:
    return {
        "headline": headline,
        "summary": summary,
        "claims": [{"text": "中期击沉得梅因", "fact_refs": ["E2"]}],
        "role_fit": {"verdict": "exemplary", "note": "又肉又会烤"},
        "tone": "positive",
    }


def test_gate_rejects_wrong_sequencing_words() -> None:
    fs = _fs()
    ids = {e["ship"]: e["id"] for e in fs["evidence"] if e["kind"] == "victim"}
    bad = _reply("你全程没死，托尔被你点着烤得够呛，最后顺手抬走得梅因。")
    bad["claims"][0]["fact_refs"] = [ids["得梅因"]]
    _, reasons = validate_llm_summary(bad, fs)
    assert "timeline_order:得梅因" in reasons

    good = _reply("中期你一套核心区直接把得梅因送回港口，之后一路站稳烤托尔，打到收尾也没死。")
    good["claims"][0]["fact_refs"] = [ids["得梅因"]]
    out, reasons = validate_llm_summary(good, fs)
    assert reasons == [] and out is not None

    en = _fs("en")
    en_ids = {e["ship"]: e["id"] for e in en["evidence"] if e["kind"] == "victim"}
    bad_en = _reply("You never died and finally deleted Des Moines.", headline="Unkillable grill")
    bad_en["claims"] = [{"text": "sank Des Moines mid game", "fact_refs": [en_ids["Des Moines"]]}]
    _, reasons = validate_llm_summary(bad_en, en)
    assert "timeline_order:Des Moines" in reasons
