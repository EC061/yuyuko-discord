"""Comprehensive tests for Post-Game Summary v2: Tier A v5, ShipProfiles, Tier B verifier, Grounding Gate & Squad Dedup."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx

from wows_bot.db.accounts_repo import AccountsRepository
from wows_bot.db.repository import ShipMeta
from wows_bot.db.schema import DatabaseManager
from wows_bot.services.llm_prompts import PROMPT_VERSION
from wows_bot.services.llm_summary import LLMSummaryService, validate_llm_summary
from wows_bot.services.postgame_analyzer import (
    FACT_SHEET_SCHEMA_VERSION,
    build_deterministic_summary_v2,
    build_match_fact_sheet,
    compute_battle_key,
    validate_and_derive_timeline,
)
from wows_bot.services.replay_results import (
    BUNDLED_DIR,
    NORMALIZATION_VERSION,
    canonical_public_fingerprint,
    merge_results,
    normalize_results,
)
from wows_bot.services.ship_profiles import (
    ROLE_LABELS,
    load_archetype_overrides,
    resolve_ship_profile,
)


def _bundled_constants() -> dict[str, Any]:
    return json.loads((BUNDLED_DIR / "13533378.json").read_text(encoding="utf-8"))


def _make_raw_battle(
    *,
    uploader_id: int = 1001,
    include_interactions: bool = True,
    corrupt_interactions: bool = False,
) -> dict[str, Any]:
    const = _bundled_constants()
    idx = const["CLIENT_PUBLIC_RESULTS_INDICES"]
    cvid = const["CLIENT_VEH_INTERACTION_DETAILS"]
    row_len = max(idx.values()) + 1

    def mk_row(
        *,
        aid: int,
        name: str,
        ship_id: int,
        team_id: int,
        dmg_ap: int,
        frags: int,
        xp: int,
        alive: bool,
        life_sec: int,
        max_hp: int,
        rem_hp: int,
        recv_sub_torp: int = 0,
        recv_dutch_air: int = 0,
        recv_fire: int = 0,
        recv_ap: int = 0,
        agro_art: int = 500_000,
        agro_tpd: int = 100_000,
        killer_veh_id: int = 0,
        killer_weapon: int = 0,
        interactions: dict[str, list[Any]] | None = None,
    ) -> list[Any]:
        r: list[Any] = [0] * row_len
        r[idx["account_db_id"]] = aid
        r[idx["name"]] = name
        if "clan_tag" in idx:
            r[idx["clan_tag"]] = ""
        r[idx["vehicle_type_id"]] = ship_id
        r[idx["team_id"]] = team_id
        r[idx["damage"]] = dmg_ap
        r[idx["damage_main_ap"]] = dmg_ap
        r[idx["ships_killed"]] = frags
        r[idx["exp"]] = xp
        r[idx["raw_exp"]] = xp
        r[idx["scouting_damage"]] = 15_000
        r[idx["agro_art"]] = agro_art
        r[idx["agro_tpd"]] = agro_tpd
        r[idx["is_alive"]] = alive
        r[idx["life_time_sec"]] = life_sec
        r[idx["max_health"]] = max_hp
        r[idx["remained_hp"]] = rem_hp
        r[idx["received_damage_tpd_alter"]] = recv_sub_torp
        r[idx["received_damage_bomb_airsupport"]] = recv_dutch_air
        r[idx["received_damage_bomb"]] = recv_dutch_air + 3000  # 3000 CV + Dutch airstrike
        r[idx["received_damage_fire"]] = recv_fire
        r[idx["received_damage_main_ap"]] = recv_ap
        if "killer_veh_id" in idx:
            r[idx["killer_veh_id"]] = killer_veh_id
        if "killer_weapon" in idx:
            r[idx["killer_weapon"]] = killer_weapon
        if "interactions" in idx:
            r[idx["interactions"]] = interactions or {}
        return r

    inter_row = [0] * len(cvid)
    if include_interactions:
        inter_row[cvid.index("damage_main_ap")] = 999_999 if corrupt_interactions else 45_000
        inter_row[cvid.index("citadels")] = 4
        inter_row[cvid.index("is_killed")] = 1

    ppi = {
        "101": mk_row(
            aid=1001, name="Alpha", ship_id=4179605456, team_id=0, dmg_ap=45_000, frags=1, xp=1800,
            alive=True, life_sec=700, max_hp=70_000, rem_hp=25_000,
            recv_sub_torp=14_000, recv_dutch_air=8_000, recv_fire=22_000, recv_ap=20_000,
            interactions={"201": inter_row} if include_interactions else {},
        ),
        "102": mk_row(
            aid=1002, name="Squadmate", ship_id=4179605457, team_id=0, dmg_ap=30_000, frags=0, xp=1200,
            alive=True, life_sec=700, max_hp=43_300, rem_hp=30_000,
        ),
        "201": mk_row(
            aid=2001, name="EnemyDD", ship_id=4179605458, team_id=1, dmg_ap=12_000, frags=0, xp=600,
            alive=False, life_sec=320, max_hp=20_000, rem_hp=0,
            killer_veh_id=101, killer_weapon=17,  # AP_SHELL
        ),
    }
    common = [0] * len(const["COMMON_RESULTS"])
    common[const["COMMON_RESULTS"].index("duration_sec")] = 700
    common[const["COMMON_RESULTS"].index("winner_team_id")] = 0
    common[const["COMMON_RESULTS"].index("win_type_id")] = 17  # SCORE
    common[const["COMMON_RESULTS"].index("game_mode")] = 7

    return {
        "arenaUniqueID": 9876543210,
        "accountDBID": uploader_id,
        "playersPublicInfo": ppi,
        "commonList": common,
    }


def test_tier_a_v5_deep_extraction_and_threat_subtypes() -> None:
    const = _bundled_constants()
    out = normalize_results(_make_raw_battle(), const)
    assert out["normalization_version"] == NORMALIZATION_VERSION == 5
    assert out["battle_context"]["finish_reason"] == "SCORE"
    assert len(out["kill_feed"]) == 1
    assert out["first_blood"]["weapon"] == "AP_SHELL"
    assert out["team_alive_curve"][0]["teams"] == {"0": 2, "1": 1}
    assert out["team_alive_curve"][-1]["teams"] == {"0": 2, "1": 0}

    alpha = next(p for p in out["players"] if p["account_db_id"] == 1001)
    assert alpha["vehicle_id"] == 101
    assert alpha["potential_breakdown"]["artillery"] == 500_000
    assert alpha["potential_breakdown"]["torpedo"] == 100_000
    # Threat sub-channels separated without double-counting Dutch airstrike vs CV aircraft
    sub = alpha["received_threat_subtypes"]
    assert sub["sub_homing_torp"] == 14_000
    assert sub["dutch_airstrike"] == 8_000
    assert sub["cv_aircraft"] == 3_000
    assert sub["fire"] == 22_000
    # damage_received = 14k + (8k+3k) + 22k + 20k = 67k; lost HP = 70k - 25k = 45k -> healed_hp_min = 22k
    assert alpha["damage_received"] == 67_000
    assert alpha["healed_hp_min"] == 22_000

    # Perspective-scoped interactions preserved
    edges = out["perspectives"]["1001"]["interactions_dealt"]["1001"]
    assert len(edges) == 1
    assert edges[0]["target_veh_id"] == 201
    assert edges[0]["citadels"] == 4
    assert edges[0]["killed"] is True


def test_corrupt_interactions_rejected_without_failing_upload() -> None:
    const = _bundled_constants()
    out = normalize_results(_make_raw_battle(corrupt_interactions=True), const)
    assert out["perspectives"] == {}
    assert len(out["players"]) == 3


def test_squadmate_merge_frozen_fingerprint_zero_409_conflict() -> None:
    const = _bundled_constants()
    # Uploader 1 has interactions; Uploader 2 has no interactions -> identical frozen v4 fingerprint!
    r1 = normalize_results(_make_raw_battle(uploader_id=1001, include_interactions=True), const)
    r2 = normalize_results(_make_raw_battle(uploader_id=1002, include_interactions=False), const)
    assert canonical_public_fingerprint(r1) == canonical_public_fingerprint(r2)

    merged = merge_results(r2, r1)
    assert merged["uploader_account_db_ids"] == [1001, 1002]
    assert "1001" in merged["perspectives"]


def test_ship_profile_resolution_and_optional_slots() -> None:
    mino = ShipMeta(ship_id=1, name_en="Minotaur", name_zh="米诺陶", tier=10, ship_type="Cruiser", nation="uk", is_premium=False, is_special=False, icon_small="", icon_medium="", icon_large="")
    p_unknown = resolve_ship_profile(mino)
    assert "no_he_shells" in p_unknown.anti_capabilities
    assert "smoke_or_radar" in p_unknown.unknown_slots

    p_radar = resolve_ship_profile(mino, equipped_consumables=["radar", "superheal"])
    assert "radar" in p_radar.equipped_capabilities
    assert "no_smoke_equipped" in p_radar.anti_capabilities
    assert p_radar.unknown_slots == ()

    halland = ShipMeta(ship_id=2, name_en="Halland", name_zh="哈兰", tier=10, ship_type="Destroyer", nation="europe", is_premium=False, is_special=False, icon_small="", icon_medium="", icon_large="")
    p_hal = resolve_ship_profile(halland)
    assert "no_smoke" in p_hal.anti_capabilities


def test_tier_b_timeline_70k_to_10k_sustained_vs_sudden_drop_and_gap() -> None:
    player_row = {
        "max_health": 70_000,
        "remained_hp": 10_000,
        "survived": True,
        "life_time_sec": 600,
        "damage": 90_000,
        "damage_received": 60_000,
        "potential": 1_000_000,
    }

    # Case 1: 70,000 -> 10,000 HP continuously over 5 minutes (every 10s) + verified sub homing torp hit inside
    pts = [{"t_ms": 240_000 + i * 10_000, "hp": 70_000 - i * 2_000} for i in range(31)]
    derived, flags = validate_and_derive_timeline(
        {
            "self_hp_curve": pts,
            "decode_intervals": [{"start_ms": 240_000, "end_ms": 540_000}],
            "verified_hits": [{"t_ms": 360_000, "hp_lost": 12_000, "cause": "sub_homing_torp", "hits": 2}],
        },
        player_row=player_row,
        duration_sec=600,
    )
    assert flags["hp_curve_valid"] is True
    assert flags["pursuit_valid"] is False
    assert len(derived["sustained_hp_loss"]) == 1
    span = derived["sustained_hp_loss"][0]
    assert span["start_hp"] == 70_000 and span["end_hp"] == 10_000 and span["duration_sec"] == 300
    assert any(d.get("verified_cause") == "sub_homing_torp" for d in derived["sudden_hp_drops"])

    # Case 2: Single-update 70,000 -> 10,000 HP drop (1 second) -> sudden_hp_drop, NOT sustained_hp_loss
    derived2, flags2 = validate_and_derive_timeline(
        {
            "self_hp_curve": [{"t_ms": 300_000, "hp": 70_000}, {"t_ms": 301_000, "hp": 10_000}],
            "decode_intervals": [{"start_ms": 300_000, "end_ms": 301_000}],
        },
        player_row=player_row,
        duration_sec=600,
    )
    assert flags2["hp_curve_valid"] is True
    assert derived2["sustained_hp_loss"] == []
    assert len(derived2["sudden_hp_drops"]) == 1
    assert derived2["sudden_hp_drops"][0]["hp_lost"] == 60_000

    # Case 3: Forged final HP when Tier A says dead -> rejected
    dead_row = {**player_row, "survived": False, "remained_hp": 0, "life_time_sec": 540}
    _, flags3 = validate_and_derive_timeline(
        {
            "self_hp_curve": [{"t_ms": 240_000, "hp": 70_000}, {"t_ms": 540_000, "hp": 45_000}],
            "decode_intervals": [{"start_ms": 240_000, "end_ms": 540_000}],
        },
        player_row=dead_row,
        duration_sec=600,
    )
    assert flags3["hp_curve_valid"] is False


    # Case 4: Single 300s unsampled gap (70k -> 10k in 1 step) must NOT be classified as sustained_hp_loss
    derived4, flags4 = validate_and_derive_timeline(
        {
            "self_hp_curve": [{"t_ms": 240_000, "hp": 70_000}, {"t_ms": 540_000, "hp": 10_000}],
            "decode_intervals": [{"start_ms": 240_000, "end_ms": 540_000}],
        },
        player_row=player_row,
        duration_sec=600,
    )
    assert flags4["hp_curve_valid"] is True
    assert derived4["sustained_hp_loss"] == []

    # Case 5: Forged hit/DoT against zero damage_received is rejected
    zero_recv_row = {**player_row, "damage_received": 0, "remained_hp": 70_000}
    derived5, _ = validate_and_derive_timeline(
        {
            "self_hp_curve": [{"t_ms": 0, "hp": 70_000}, {"t_ms": 600_000, "hp": 70_000}],
            "decode_intervals": [{"start_ms": 0, "end_ms": 600_000}],
            "verified_hits": [{"t_ms": 100_000, "hp_lost": 15_000, "cause": "citadel"}],
            "dot_pressure": [{"dot_kind": "flood", "start_ms": 100_000, "end_ms": 150_000, "hp_lost": 10_000}],
        },
        player_row=zero_recv_row,
        duration_sec=600,
    )
    assert derived5["sudden_hp_drops"] == []
    assert derived5["dot_pressure"] == []


def test_grounding_gate_rejects_anti_cap_pursuit_and_timestamps() -> None:
    fact_sheet = {
        "data_tier": "wg_api_exact",
        "lang": "zh",
        "subject": {"rating_0_10": 8.1},
        "ship_profile": {
            "name": "米诺陶",
            "anti_capabilities": ["no_he_shells", "no_smoke_equipped"],
            "unknown_slots": [],
        },
        "evidence": [{"id": "E1", "kind": "wg_api_totals", "damage": 98000, "frags": 2}],
    }
    bad = {
        "headline": "米诺陶第5分钟拉烟追击取胜",
        "summary": "你用HE点火并拉烟追击敌人拿下胜利。",
        "claims": [{"text": "打出9.8万伤害", "fact_refs": ["E99"]}],
        "role_fit": {"verdict": "exemplary", "note": "表现出色"},
        "coaching_tip": "继续拉烟洗甲板。",
        "tone": "negative",
    }
    out, reasons = validate_llm_summary(bad, fact_sheet)
    assert out is None
    assert "unknown_fact_refs:E99" in reasons
    assert "hallucinated_timestamp" in reasons
    assert "hallucinated_pursuit" in reasons
    assert "anti_cap_smoke" in reasons
    assert "anti_cap_he" in reasons
    assert "tone_mismatch_high_rating" in reasons

    # Explicit negation ("未带烟") + valid ref + positive tone passes!
    good = {
        "headline": "雷达米诺陶稳健输出带队取胜",
        "summary": "未带烟雾的米诺陶这把靠雷达和AP把对面驱逐点得明明白白，赢得漂亮。",
        "claims": [{"text": "全场打出9.8万伤害与2击杀", "fact_refs": ["E1"]}],
        "role_fit": {"verdict": "exemplary", "note": "发挥了纯AP轻巡的核心威力。"},
        "coaching_tip": "未带烟时注意利用岛屿掩体控制交战距离。",
        "tone": "positive",
    }
    # Fabricated large number (999,000) against a 98,000-damage evidence item is rejected
    fab_num = {
        **good,
        "claims": [{"text": "全场打出999,000伤害", "fact_refs": ["E1"]}],
    }
    fab_out, fab_reasons = validate_llm_summary(fab_num, fact_sheet)
    assert fab_out is None
    assert any(r.startswith("claim_ungrounded_number:") for r in fab_reasons)

    ok_out, ok_reasons = validate_llm_summary(good, fact_sheet)
    assert ok_out is not None and ok_reasons == []


@pytest.mark.asyncio
async def test_battle_scoped_dedup_one_generation_across_squad(tmp_path: Path) -> None:
    dbm = DatabaseManager(tmp_path / "test.db").open()
    try:
        accounts = AccountsRepository(dbm)
        svc = LLMSummaryService(
            enabled=True,
            base_url="https://llm.test/v1",
            api_key="test-key",
            model="qwen3.8-flash-next",
            deployment_scope="prod",
        )
        ship = ShipMeta(ship_id=1, name_en="Yamato", name_zh="大和", tier=10, ship_type="Battleship", nation="japan", is_premium=False, is_special=False, icon_small="", icon_medium="", icon_large="")
        match_doc = {"id": "m1", "realm": "na", "correlation_key": "corr_shared_1", "match_group": "pvp", "outcome": "win", "map_display_name": "North"}
        player_view = {"account_id": 1001, "ship_id": 1, "is_self": True, "actual_rating": 7.5, "actual_damage": 120_000, "actual_frags": 2, "post_status": "exact"}
        fact_sheet, profile, _, rev = build_match_fact_sheet(
            match_doc=match_doc, player_view=player_view, replay_results=None, timeline_row=None, ships_meta={1: ship}, lang="zh"
        )
        bkey = compute_battle_key(match_doc, None)

        llm_reply = {
            "headline": "大和稳健输出带队取胜",
            "summary": "大和这把站稳正面一路轰过去，对面战列线被你按着打，赢得很轻松。",
            "claims": [{"text": "全场打出12万伤害、2击杀", "fact_refs": ["E1"]}],
            "role_fit": {"verdict": "exemplary", "note": "精准发挥460mm主炮压制力。"},
            "coaching_tip": "保持中远距离交叉火力并留意侧翼鱼雷。",
            "tone": "positive",
        }
        call_count = 0

        def _handler(request: httpx.Request) -> httpx.Response:
            nonlocal call_count
            call_count += 1
            return httpx.Response(
                200,
                json={"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(llm_reply, ensure_ascii=False)}}]},
            )

        with respx.mock:
            respx.post("https://llm.test/v1/chat/completions").mock(side_effect=_handler)
            # Two squadmates / clients request the same player in the same battle concurrently
            r1, r2 = await asyncio.gather(
                svc.generate_and_cache(accounts_repo=accounts, battle_key=bkey, subject_account_db_id=1001, fact_sheet=fact_sheet, profile=profile, input_revision=rev),
                svc.generate_and_cache(accounts_repo=accounts, battle_key=bkey, subject_account_db_id=1001, fact_sheet=fact_sheet, profile=profile, input_revision=rev),
            )
            # Third client reads cached result -> still 1 LLM call total!
            r3 = await svc.generate_and_cache(accounts_repo=accounts, battle_key=bkey, subject_account_db_id=1001, fact_sheet=fact_sheet, profile=profile, input_revision=rev)

        assert call_count == 1
        assert r3["status"] == "ready"
        assert r3["generator_kind"] == "llm"
        assert r3["summary"]["headline"] == llm_reply["headline"]
        await svc.aclose()
    finally:
        dbm.close()


def test_role_labels_cover_all_overrides_and_localize_deterministic_summary() -> None:
    overrides = load_archetype_overrides()
    all_roles = {
        entry["primary_role"]
        for section in ("ships_by_name", "class_defaults")
        for entry in (overrides.get(section) or {}).values()
        if entry.get("primary_role")
    }
    assert all_roles <= set(ROLE_LABELS.keys())

    # Unlisted BB uses class default `mainline_bb` in structured data, localized label in prose
    hannover = ShipMeta(
        ship_id=99, name_en="Hannover", name_zh="汉诺威", tier=11,
        ship_type="Battleship", nation="germany", is_premium=False, is_special=True,
        icon_small="", icon_medium="", icon_large="",
    )
    match_doc = {"id": "m2", "realm": "na", "correlation_key": "c2", "match_group": "pvp", "outcome": "win", "map_display_name": "North"}
    player_view = {"account_id": 1001, "ship_id": 99, "is_self": True, "actual_rating": 9.6, "actual_damage": 248_800, "actual_frags": 4, "post_status": "exact"}
    fs_zh, prof_zh, _, _ = build_match_fact_sheet(
        match_doc=match_doc, player_view=player_view, replay_results=None, timeline_row=None, ships_meta={99: hannover}, lang="zh"
    )
    assert prof_zh.primary_role == "mainline_bb"
    assert fs_zh["ship_profile"]["primary_role"] == "mainline_bb"
    det_zh = build_deterministic_summary_v2(fs_zh, prof_zh)
    assert "mainline_bb" not in det_zh["summary"]
    assert "主力战列舰" in det_zh["summary"]

    fs_en, prof_en, _, _ = build_match_fact_sheet(
        match_doc=match_doc, player_view=player_view, replay_results=None, timeline_row=None, ships_meta={99: hannover}, lang="en"
    )
    det_en = build_deterministic_summary_v2(fs_en, prof_en)
    assert "mainline_bb" not in det_en["summary"]
    assert "Mainline BB" in det_en["summary"]

    # Unknown custom role slug falls back to localized ship class name
    custom_prof = resolve_ship_profile(
        hannover, stored_profile={"primary_role": "custom_unmapped_role"}
    )
    assert custom_prof.primary_role == "custom_unmapped_role"
    assert custom_prof.role_label("zh") == "战列舰"
    assert custom_prof.role_label("en") == "Battleship"

    # Killer weapon internal enum (ATBA) is localized before reaching the LLM fact sheet
    raw_atba = _make_raw_battle()
    const = _bundled_constants()
    idx = const["CLIENT_PUBLIC_RESULTS_INDICES"]
    raw_atba["playersPublicInfo"]["101"][idx["is_alive"]] = False
    raw_atba["playersPublicInfo"]["101"][idx["killer_veh_id"]] = 201
    raw_atba["playersPublicInfo"]["101"][idx["killer_weapon"]] = 2  # ATBA
    norm_atba = normalize_results(raw_atba, const)
    fs_death_zh, _, _, _ = build_match_fact_sheet(
        match_doc=match_doc, player_view=player_view, replay_results=norm_atba, timeline_row=None, ships_meta={99: hannover}, lang="zh"
    )
    death_ev_zh = next(e for e in fs_death_zh["evidence"] if e["kind"] == "death")
    assert death_ev_zh["killer_weapon"] == "副炮"

    fs_death_en, _, _, _ = build_match_fact_sheet(
        match_doc=match_doc, player_view=player_view, replay_results=norm_atba, timeline_row=None, ships_meta={99: hannover}, lang="en"
    )
    death_ev_en = next(e for e in fs_death_en["evidence"] if e["kind"] == "death")
    assert death_ev_en["killer_weapon"] == "secondaries"


def test_tier_b_rejects_above_cap_hp_curve_while_tier_a_buffed_hp_attaches() -> None:
    const = _bundled_constants()
    raw = _make_raw_battle()
    idx = const["CLIENT_PUBLIC_RESULTS_INDICES"]
    # Buffed remained_hp above max_health in Tier A succeeds and suppresses healed_hp_min
    raw["playersPublicInfo"]["101"][idx["remained_hp"]] = 85_000
    out = normalize_results(raw, const)
    alpha = next(p for p in out["players"] if p["account_db_id"] == 1001)
    assert alpha["remained_hp"] == 85_000
    assert alpha["healed_hp_min"] is None

    # Tier B verifier still strictly rejects HP curves above 1.05 * max_health + 100
    _, flags = validate_and_derive_timeline(
        {
            "self_hp_curve": [{"t_ms": 0, "hp": 70_000}, {"t_ms": 300_000, "hp": 85_000}],
            "decode_intervals": [{"start_ms": 0, "end_ms": 300_000}],
        },
        player_row=alpha,
        duration_sec=700,
    )
    assert flags["hp_curve_valid"] is False


@pytest.mark.asyncio
async def test_llm_disabled_returns_unavailable_and_only_fallback_on_failure(tmp_path: Path) -> None:
    dbm = DatabaseManager(tmp_path / "test.db").open()
    try:
        accounts = AccountsRepository(dbm)
        ship = ShipMeta(
            ship_id=1, name_en="Yamato", name_zh="大和", tier=10,
            ship_type="Battleship", nation="japan", is_premium=False, is_special=False,
            icon_small="", icon_medium="", icon_large="",
        )
        match_doc = {"id": "m1", "realm": "na", "correlation_key": "c1", "match_group": "pvp", "outcome": "win", "map_display_name": "North"}
        player_view = {"account_id": 1001, "ship_id": 1, "is_self": True, "actual_rating": 7.5, "actual_damage": 120_000, "actual_frags": 2, "post_status": "exact"}
        fact_sheet, profile, _, rev = build_match_fact_sheet(
            match_doc=match_doc, player_view=player_view, replay_results=None, timeline_row=None, ships_meta={1: ship}, lang="zh"
        )
        bkey = compute_battle_key(match_doc, None)

        # 1. LLM disabled -> unavailable, summary=None, nothing cached
        disabled_svc = LLMSummaryService(
            enabled=False, base_url="https://llm.test/v1", api_key="", model="qwen3.8-flash-next", deployment_scope="prod"
        )
        res_off = await disabled_svc.generate_and_cache(
            accounts_repo=accounts, battle_key=bkey, subject_account_db_id=1001,
            fact_sheet=fact_sheet, profile=profile, input_revision=rev,
        )
        assert res_off["status"] == "unavailable"
        assert res_off["summary"] is None
        assert accounts.get_ai_summary(
            deployment_scope="prod", battle_key=bkey, subject_account_db_id=1001,
            lang="zh", input_revision=rev, model_id="qwen3.8-flash-next",
            prompt_version=PROMPT_VERSION, schema_version=FACT_SHEET_SCHEMA_VERSION,
        ) is None

        # 2. Legacy deterministic_v2 cached row is ignored/replaced when LLM is enabled
        accounts.claim_ai_summary_job(
            deployment_scope="prod", battle_key=bkey, subject_account_db_id=1001,
            lang="zh", input_revision=rev, model_id="qwen3.8-flash-next",
            prompt_version=PROMPT_VERSION, schema_version=FACT_SHEET_SCHEMA_VERSION,
            lease_token="legacy", lease_ttl_seconds=60,
        )
        accounts.publish_ai_summary(
            deployment_scope="prod", battle_key=bkey, subject_account_db_id=1001,
            lang="zh", input_revision=rev, model_id="qwen3.8-flash-next",
            prompt_version=PROMPT_VERSION, schema_version=FACT_SHEET_SCHEMA_VERSION,
            lease_token="legacy", generator_kind="deterministic_v2",
            summary=build_deterministic_summary_v2(fact_sheet, profile),
        )

        # 3. LLM enabled & endpoint fails -> returns failed_cooldown + localized fallback
        enabled_svc = LLMSummaryService(
            enabled=True, base_url="https://llm.test/v1", api_key="k", model="qwen3.8-flash-next", deployment_scope="prod"
        )
        with respx.mock:
            respx.post("https://llm.test/v1/chat/completions").mock(return_value=httpx.Response(503))
            res_fail = await enabled_svc.generate_and_cache(
                accounts_repo=accounts, battle_key=bkey, subject_account_db_id=1001,
                fact_sheet=fact_sheet, profile=profile, input_revision=rev,
            )
        assert res_fail["status"] == "failed_cooldown"
        assert res_fail["generator_kind"] == "deterministic_v2"
        assert res_fail["summary"] is not None
        assert "sniper_bb" not in res_fail["summary"]["summary"]
        assert "狙击战列舰" in res_fail["summary"]["summary"]

        # 4. Two more failures trip the circuit breaker (3 total); a 4th battle whose request
        # never ran must return `unavailable` (summary=None) and NOT persist `failed_cooldown`.
        call_count = 0

        def _fail_503(_req: httpx.Request) -> httpx.Response:
            nonlocal call_count
            call_count += 1
            return httpx.Response(503)

        with respx.mock:
            respx.post("https://llm.test/v1/chat/completions").mock(side_effect=_fail_503)
            for idx in (2, 3):
                r_err = await enabled_svc.generate_and_cache(
                    accounts_repo=accounts, battle_key=f"battle_{idx}", subject_account_db_id=1001,
                    fact_sheet=fact_sheet, profile=profile, input_revision=rev,
                )
                assert r_err["status"] == "failed_cooldown"
            assert call_count == 2  # +1 earlier = 3 consecutive failures -> circuit open
            assert enabled_svc.is_circuit_open()

            r_fourth = await enabled_svc.generate_and_cache(
                accounts_repo=accounts, battle_key="battle_4", subject_account_db_id=1001,
                fact_sheet=fact_sheet, profile=profile, input_revision=rev,
            )
        assert call_count == 2
        assert r_fourth["status"] == "unavailable"
        assert r_fourth["summary"] is None
        assert accounts.get_ai_summary(
            deployment_scope="prod", battle_key="battle_4", subject_account_db_id=1001,
            lang="zh", input_revision=rev, model_id="qwen3.8-flash-next",
            prompt_version=PROMPT_VERSION, schema_version=FACT_SHEET_SCHEMA_VERSION,
        ) is None
        await enabled_svc.aclose()
    finally:
        dbm.close()


def test_summary_routes_enforce_llm_only_contract(tmp_path: Path) -> None:
    from fastapi.testclient import TestClient

    from wows_bot.api.app import ApiContainer, create_api_app
    from wows_bot.clients.wg_api import WGApiClient
    from wows_bot.clients.yuyuko_rank import YuyukoRankClient
    from wows_bot.config import Settings
    from wows_bot.db.repository import Repository
    from wows_bot.services.auth import AuthService
    from wows_bot.services.events import EventBus
    from wows_bot.services.mailer import MailerService
    from wows_bot.services.queries import QueryService
    from wows_bot.services.radar import RadarService

    dbm = DatabaseManager(tmp_path / "routes.db").open()
    try:
        repo = Repository(dbm)
        accounts = AccountsRepository(dbm)
        settings = Settings(
            db_path=tmp_path / "routes.db",
            data_dir=tmp_path,
            jwt_secret="x" * 40,
            api_enabled=True,
            discord_enabled=False,
            workers_enabled=False,
            llm_summary_enabled=False,
        )
        mailer = MailerService(settings, send_hook=None)
        wg = WGApiClient("test_wg_key", rate_per_sec=500.0)
        yuyuko = YuyukoRankClient("https://example.invalid", enabled=False)
        queries = QueryService(repo, wg, yuyuko)
        events = EventBus()
        auth = AuthService(settings, accounts, mailer)
        radar = RadarService(repo, accounts, wg, events, constants_cache_dir=tmp_path / "c")
        acc = accounts.create_email_account(
            email="u@example.com",
            password_hash="hash",
            display_name="Player",
            is_approved=True,
            email_verified=True,
        )
        accounts.save_live_match(
            {
                "id": "m_route_1",
                "owner_account_id": acc.id,
                "ingest_idempotency_key": "idem_m_route_1",
                "correlation_key": "corr_route_1",
                "realm": "na",
                "map_name": "North",
                "map_display_name": "North",
                "match_group": "pvp",
                "game_logic": "Domination",
                "started_at": 1_700_000_000,
                "ended_at": 1_700_000_600,
                "deadline_at": 1_700_001_860,
                "status": "completed",
                "outcome": "win",
                "rating_model_version": "v2",
                "summary": {},
                "players": [
                    {
                        "account_id": 1001,
                        "nickname": "Player",
                        "team": "friendly",
                        "is_self": True,
                        "ship_id": 1,
                        "ship_name_en": "Yamato",
                        "ship_name_zh": "大和",
                        "ship_tier": 10,
                        "ship_type": "Battleship",
                        "post_status": "exact",
                        "actual_rating": 8.0,
                        "actual_damage": 150_000,
                        "actual_frags": 2,
                    }
                ],
                "coverage": {},
                "created_at": 1_700_000_000,
                "updated_at": 1_700_000_600,
            }
        )
        container = ApiContainer(
            settings=settings,
            repo=repo,
            accounts=accounts,
            auth=auth,
            queries=queries,
            radar=radar,
            events=events,
            llm_summary=LLMSummaryService(
                enabled=False, base_url="", api_key="", model="qwen3.8-flash-next", deployment_scope="prod"
            ),
        )
        app = create_api_app(container)
        token = auth.issue_access_token(acc)
        headers = {"Authorization": f"Bearer {token}"}

        with TestClient(app) as client:
            r_get = client.get("/api/v1/radar/matches/m_route_1/players/1001/summary?lang=zh", headers=headers)
            assert r_get.status_code == 200
            body_get = r_get.json()
            assert body_get["status"] == "unavailable"
            assert body_get["llm_enabled"] is False
            assert body_get["summary"] is None

            r_post = client.post("/api/v1/radar/matches/m_route_1/players/1001/summary?lang=zh", headers=headers)
            assert r_post.status_code == 200
            body_post = r_post.json()
            assert body_post["status"] == "unavailable"
            assert body_post["llm_enabled"] is False
            assert body_post["summary"] is None

            # Switch to enabled LLM in active failed_cooldown -> serves fallback summary
            enabled_svc = LLMSummaryService(
                enabled=True, base_url="https://llm.test/v1", api_key="k", model="qwen3.8-flash-next", deployment_scope="prod"
            )
            container.llm_summary = enabled_svc
            bkey = body_get["battle_key"]
            rev = body_get["input_revision"]
            accounts.claim_ai_summary_job(
                deployment_scope="prod", battle_key=bkey, subject_account_db_id=1001,
                lang="zh", input_revision=rev, model_id="qwen3.8-flash-next",
                prompt_version=PROMPT_VERSION, schema_version=FACT_SHEET_SCHEMA_VERSION,
                lease_token="tok", lease_ttl_seconds=60,
            )
            accounts.fail_ai_summary_cooldown(
                deployment_scope="prod", battle_key=bkey, subject_account_db_id=1001,
                lang="zh", input_revision=rev, model_id="qwen3.8-flash-next",
                prompt_version=PROMPT_VERSION, schema_version=FACT_SHEET_SCHEMA_VERSION,
                lease_token="tok", cooldown_seconds=60,
            )
            r_cd = client.post("/api/v1/radar/matches/m_route_1/players/1001/summary?lang=zh", headers=headers)
            assert r_cd.status_code == 200
            body_cd = r_cd.json()
            assert body_cd["status"] == "failed_cooldown"
            assert body_cd["generator_kind"] == "deterministic_v2"
            assert body_cd["summary"] is not None
            assert "mainline_bb" not in body_cd["summary"]["summary"]
    finally:
        dbm.close()


@pytest.mark.asyncio
async def test_auto_generate_self_summary_triggers_on_replay_and_broadcasts_ws(tmp_path: Path) -> None:
    from wows_bot.api.app import ApiContainer
    from wows_bot.api.routes_radar import _SUMMARY_BG_TASKS, _maybe_auto_generate_self_summary
    from wows_bot.clients.wg_api import WGApiClient
    from wows_bot.clients.yuyuko_rank import YuyukoRankClient
    from wows_bot.config import Settings
    from wows_bot.db.repository import Repository
    from wows_bot.services.auth import AuthService
    from wows_bot.services.events import EventBus
    from wows_bot.services.mailer import MailerService
    from wows_bot.services.queries import QueryService
    from wows_bot.services.radar import RadarService

    dbm = DatabaseManager(tmp_path / "auto.db").open()
    try:
        repo = Repository(dbm)
        accounts = AccountsRepository(dbm)
        settings = Settings(
            db_path=tmp_path / "auto.db",
            data_dir=tmp_path,
            jwt_secret="x" * 40,
            api_enabled=True,
            discord_enabled=False,
            workers_enabled=False,
            llm_summary_enabled=True,
            llm_auto_generate_self=True,
        )
        events = EventBus()
        svc = LLMSummaryService(
            enabled=True,
            base_url="https://llm.test/v1",
            api_key="k",
            model="qwen3.8-flash-next",
            deployment_scope="prod",
        )
        acc = accounts.create_email_account(
            email="auto@example.com",
            password_hash="hash",
            display_name="AutoPlayer",
            is_approved=True,
            email_verified=True,
        )
        accounts.save_live_match(
            {
                "id": "m_auto_1",
                "owner_account_id": acc.id,
                "ingest_idempotency_key": "idem_m_auto_1",
                "correlation_key": "corr_auto_1",
                "realm": "na",
                "map_name": "North",
                "map_display_name": "North",
                "match_group": "pvp",
                "game_logic": "Domination",
                "started_at": 1_700_000_000,
                "ended_at": 1_700_000_600,
                "deadline_at": 1_700_001_860,
                "status": "completed",
                "outcome": "win",
                "rating_model_version": "v2",
                "summary": {},
                "players": [
                    {
                        "account_id": 1001,
                        "nickname": "AutoPlayer",
                        "team": "friendly",
                        "is_self": True,
                        "ship_id": 1,
                        "ship_name_en": "Yamato",
                        "ship_name_zh": "大和",
                        "ship_tier": 10,
                        "ship_type": "Battleship",
                        "post_status": "exact",
                        "actual_rating": 8.0,
                        "actual_damage": 150_000,
                        "actual_frags": 2,
                    }
                ],
                "coverage": {},
                "created_at": 1_700_000_000,
                "updated_at": 1_700_000_600,
            }
        )
        mailer = MailerService(settings, send_hook=None)
        wg = WGApiClient("test_wg_key", rate_per_sec=500.0)
        yuyuko = YuyukoRankClient("https://example.invalid", enabled=False)
        container = ApiContainer(
            settings=settings,
            repo=repo,
            accounts=accounts,
            auth=AuthService(settings, accounts, mailer),
            queries=QueryService(repo, wg, yuyuko),
            radar=RadarService(repo, accounts, wg, events, constants_cache_dir=tmp_path / "c"),
            events=events,
            llm_summary=svc,
        )

        llm_reply = {
            "headline": "大和自动复盘测试成功",
            "summary": "大和这把站稳正面一路轰过去，对面根本扛不住，稳稳拿下。",
            "claims": [{"text": "全场打出15万伤害、2击杀", "fact_refs": ["E1"]}],
            "role_fit": {"verdict": "exemplary", "note": "主炮压制力拉满。"},
            "coaching_tip": "继续保持中远距离交叉火力。",
            "tone": "positive",
        }
        async with events.subscribe(acc.id) as q:
            with respx.mock:
                respx.post("https://llm.test/v1/chat/completions").mock(
                    return_value=httpx.Response(
                        200,
                        json={"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(llm_reply, ensure_ascii=False)}}]},
                    )
                )
                await _maybe_auto_generate_self_summary(container, match_id="m_auto_1", account=acc, lang="zh")
                if _SUMMARY_BG_TASKS:
                    await asyncio.gather(*list(_SUMMARY_BG_TASKS))

            ev = await asyncio.wait_for(q.get(), timeout=2.0)
            assert ev["type"] == "radar.summary_ready"
            assert ev["match_id"] == "m_auto_1"
            assert ev["status"] == "ready"
            assert ev["generator_kind"] == "llm"
        await svc.aclose()
    finally:
        dbm.close()
