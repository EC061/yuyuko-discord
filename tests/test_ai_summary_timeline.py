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
            {"t": 434, "victim_account_db_id": 2002, "victim_veh_id": 2002, "victim_ship_id": 2, "killer_db_id": ME,
             "weapon": "ARTILLERY"},
            {"t": 800, "victim_account_db_id": 2003, "victim_veh_id": 2003, "victim_ship_id": 3, "killer_db_id": 9,
             "weapon": "ARTILLERY"},
        ],
        "team_alive_curve": [{"t": 0, "teams": {"0": 12, "1": 12}}, {"t": 434, "teams": {"0": 9, "1": 8}},
                             {"t": 800, "teams": {"0": 7, "1": 1}}],
    }


def _fs(lang: str = "zh", replay: dict[str, Any] | None = None) -> dict[str, Any]:
    fs, *_ = build_match_fact_sheet(
        match_doc={"id": "m", "realm": "na", "correlation_key": "c", "match_group": "pvp", "outcome": "win"},
        player_view={"account_id": ME, "ship_id": 1, "is_self": True, "actual_rating": 9.7, "post_status": "exact"},
        replay_results=replay or _replay(), timeline_row=None, ships_meta=SHIPS, lang=lang,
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
    # Final counts come from the roster survived flags (me alive; Essex alive on the enemy side)
    assert arc[-1]["team_alive_final"] == 1 and arc[-1]["enemy_alive_final"] == 1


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
    assert "timeline_order:des moines" in reasons
    # lowercase mention still caught
    bad_en["summary"] = "You never died and finally sank des moines."
    _, reasons = validate_llm_summary(bad_en, en)
    assert "timeline_order:des moines" in reasons
    # A cue about damage, with the kill phase stated separately, is fine
    ok_en = _reply("Early on you damaged Des Moines, then sank it midgame and grilled Thor.", headline="Unkillable grill")
    ok_en["claims"] = [{"text": "sank Des Moines mid game", "fact_refs": [en_ids["Des Moines"]]}]
    out, reasons = validate_llm_summary(ok_en, en)
    assert reasons == [] and out is not None


def test_no_clock_times_in_prose_and_claim_times_must_match() -> None:
    en = _fs("en")
    vid = {e["ship"]: e["id"] for e in en["evidence"] if e["kind"] == "victim"}["Des Moines"]
    r = _reply("You sank Des Moines at 2 minutes and never looked back.", headline="Unkillable grill")
    r["claims"] = [{"text": "sank Des Moines", "fact_refs": [vid]}]
    _, reasons = validate_llm_summary(r, en)
    assert "prose_timestamp" in reasons
    r = _reply("You sank Des Moines mid game and never looked back.", headline="Unkillable grill")
    r["claims"] = [{"text": "Sank Des Moines at 3 minutes", "fact_refs": [vid]}]
    _, reasons = validate_llm_summary(r, en)
    assert "claim_timestamp_mismatch" in reasons
    r["claims"] = [{"text": "Sank Des Moines at 7:14", "fact_refs": [vid]}]
    out, reasons = validate_llm_summary(r, en)
    assert reasons == [] and out is not None


def test_overlapping_ship_names_prefer_the_longest() -> None:
    from wows_bot.services.llm_summary import _mentions

    assert _mentions("finally sank bismarck b", ["bismarck b", "bismarck"]) == ["bismarck b"]
    assert sorted(_mentions("bismarck and bismarck b", ["bismarck b", "bismarck"])) == ["bismarck", "bismarck b"]


def test_arc_flags_same_second_and_skips_untimed_death() -> None:
    rep = _replay()
    me = rep["players"][0]
    me.update(survived=False, life_time_sec=434)
    arc = next(e for e in _fs(replay=rep)["evidence"] if e["kind"] == "battle_arc")["events"]
    tied = [e for e in arc if e["t_sec"] == 434]
    assert {e["event"] for e in tied} == {"you_sank", "you_died"} and all(e.get("same_second") for e in tied)

    rep2 = _replay()
    rep2["players"][0].update(survived=False, life_time_sec=0)
    arc2 = next(e for e in _fs(replay=rep2)["evidence"] if e["kind"] == "battle_arc")["events"]
    assert "you_died" not in {e["event"] for e in arc2}


def test_kill_join_uses_account_ids_not_vehicle_ids() -> None:
    rep = _replay()
    # Thor's *vehicle* id collides with Des Moines' *account* id; Thor must not inherit that kill time.
    for rp in rep["players"]:
        if rp["account_db_id"] == 2003:
            rp["vehicle_id"] = 2002
        elif rp["account_db_id"] == 2002:
            rp["vehicle_id"] = 5002
    edges = rep["perspectives"][str(ME)]["interactions_dealt"][str(ME)]
    edges[0]["target_veh_id"] = 2002  # Thor (by vehicle id), not killed
    edges[1]["target_veh_id"] = 5002  # Des Moines (by vehicle id), killed
    victims = {e["ship"]: e for e in _fs(replay=rep)["evidence"] if e["kind"] == "victim"}
    assert "kill_t_sec" not in victims["托尔"]
    assert victims["得梅因"]["kill_t_sec"] == 434


def test_moving_a_kill_within_its_phase_changes_input_revision() -> None:
    def rev(t: int) -> str:
        r = _replay()
        r["kill_feed"][0]["t"] = t
        _, _, _, revision = build_match_fact_sheet(
            match_doc={"id": "m", "realm": "na", "correlation_key": "c", "match_group": "pvp", "outcome": "win"},
            player_view={"account_id": ME, "ship_id": 1, "is_self": True, "actual_rating": 9.7, "post_status": "exact"},
            replay_results=r, timeline_row=None, ships_meta=SHIPS, lang="zh",
        )
        return revision

    assert rev(430) != rev(440)
