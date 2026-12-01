"""Verify HTML templates and zh/en i18n rendering."""

from __future__ import annotations

from wows_bot.config import Settings
from wows_bot.db.repository import ShipMeta
from wows_bot.i18n import I18n
from wows_bot.services.renderer import CardRenderer


def test_all_card_templates_render_zh_and_en() -> None:
    settings = Settings()
    i18n = I18n(settings.locales_dir, default_lang="zh")
    renderer = CardRenderer(settings, i18n)

    division_ctx = {
        "group": {"id": 42, "realm": "na", "battle_type": "pvp_div2", "is_win": True},
        "battle_time_str": "2026-11-22 14:00 UTC",
        "records": [
            {
                "nickname": "Edward",
                "clan_tag": "ESX",
                "ship_name": "大和",
                "ship_tier": 10,
                "ship_type": "Battleship",
                "ship_icon": "",
                "battles_delta": 1,
                "damage_delta": 185000,
                "frags_delta": 3,
                "xp_delta": 2450,
                "spotting_delta": 42000,
                "planes_delta": 6,
                "hit_ratio": 34.2,
                "pr_int": 2650,
                "pr_tier_key": "super_unicum",
                "pr_color": "#a00dc5",
            },
            {
                "nickname": "Wingman",
                "clan_tag": "ESX",
                "ship_name": "哈兰",
                "ship_tier": 10,
                "ship_type": "Destroyer",
                "ship_icon": "",
                "battles_delta": 1,
                "damage_delta": 98000,
                "frags_delta": 2,
                "xp_delta": 2300,
                "spotting_delta": 88000,
                "planes_delta": 24,
                "hit_ratio": 41.0,
                "pr_int": 2200,
                "pr_tier_key": "unicum",
                "pr_color": "#d042f3",
            },
        ],
        "division_totals": {
            "damage": 283000,
            "frags": 5,
            "avg_xp": 2375,
            "avg_pr": 2425,
            "avg_pr_tier_key": "unicum",
            "avg_pr_color": "#d042f3",
        },
    }

    zh_div = renderer.render_html("match_division.html", division_ctx, lang="zh")
    en_div = renderer.render_html("match_division.html", division_ctx, lang="en")
    assert "水表警察" in zh_div
    assert "车队战绩核查" in zh_div
    assert "283,000" in zh_div
    assert "Division Inspection Report" in en_div
    assert "VICTORY" in en_div

    zh_solo = renderer.render_html("match_solo.html", division_ctx, lang="zh")
    assert "单局战绩核查" in zh_solo
    assert "水表警察" in zh_solo

    ship = ShipMeta(4276041424, "Yamato", "大和", 10, "Battleship", "japan", False, False, "", "", "")
    rank_html = renderer.render_html(
        "ship_rank.html",
        {
            "realm": "na",
            "ship": ship,
            "ship_name": "大和",
            "entries": [
                {"rank": 1, "nickname": "TopPlayer", "clan_tag": "NYARU", "battles": 300, "win_rate": 68.5, "win_rate_color": "#a00dc5", "avg_damage": 152000, "avg_frags": 1.6, "pr": 2850, "pr_color": "#a00dc5"}
            ],
            "is_global": True,
        },
        lang="zh",
    )
    assert "全服榜单" in rank_html
    assert "NYARU" in rank_html
    assert "PR (Yuyuko)" in rank_html

    local_rank_html = renderer.render_html(
        "ship_rank.html",
        {
            "realm": "na",
            "ship": ship,
            "ship_name": "Yamato",
            "entries": [],
            "is_global": False,
            "pr_source_label": "wows_numbers",
        },
        lang="en",
    )
    assert "Classic PR (WN)" in local_rank_html


def test_v2_dual_rating_and_pr_templates_and_locale_parity() -> None:
    settings = Settings()
    i18n = I18n(settings.locales_dir, default_lang="zh")
    renderer = CardRenderer(settings, i18n)

    zh_cat = i18n.catalog("zh")
    en_cat = i18n.catalog("en")
    for section in ("realms", "battle_types", "ship_types", "pr_ratings", "cards", "bot"):
        assert set(zh_cat[section].keys()) == set(en_cat[section].keys()), f"Key mismatch in {section}"

    overview_view = {
        "nickname": "YuyukoCaptain",
        "clan_tag": "YYK",
        "realm": "na",
        "account_id": 10001,
        "last_battle_str": "2026-11-30",
        "pvp": {
            "battles": 1200,
            "win_rate": 58.4,
            "win_rate_color": "#00a699",
            "survival_rate": 46.2,
            "avg_damage": 94500,
            "avg_frags": 1.15,
            "kd": 2.14,
            "avg_xp": 2150,
            "avg_planes": 4.2,
            "hit_ratio": 36.5,
            "pr": 1820,
            "pr_tier_key": "great",
            "pr_color": "#00a699",
            "pr_next": 280,
            "ship_norm_pr": 1965,
            "ship_norm_pr_color": "#00a699",
            "impact_rating": 8.35,
            "impact_rating_color": "#00a699",
        },
        "modes": {
            "pvp_solo": {
                "battles": 800,
                "win_rate": 57.0,
                "win_rate_color": "#00a699",
                "avg_damage": 91000,
                "avg_frags": 1.1,
                "pr": 1760,
                "pr_color": "#00a699",
                "ship_norm_pr": 1890,
                "impact_rating": 8.1,
            }
        },
        "class_summary": [
            {
                "ship_type": "Destroyer",
                "battles": 400,
                "win_rate": 61.2,
                "win_rate_color": "#b832e6",
                "avg_damage": 68000,
                "pr": 1950,
                "pr_color": "#00a699",
                "ship_norm_pr": 2120,
                "impact_rating": 8.8,
            }
        ],
        "top_ships": [],
        "tier_bars": [{"tier": t, "battles": 100 if t == 10 else 0, "pct": 100 if t == 10 else 0} for t in range(1, 12)],
        "pr_provenance": {"source": "wows_numbers", "total_ships": 142, "exact_ships": 138, "fallback_ships": 4},
        "replay_impact": {"impact_pr": 2080, "impact_rating": 8.9, "replay_battles": 18, "api_battles": 45, "provisional": True},
    }

    ov_zh = renderer.render_html("player_overview.html", {"view": overview_view}, lang="zh")
    ov_en = renderer.render_html("player_overview.html", {"view": overview_view}, lang="en")
    assert "8.4" in ov_zh or "8.3" in ov_zh
    assert "1,965" in ov_zh
    assert "1,820" in ov_zh
    assert "2,080" in ov_zh
    assert "138/142" in ov_zh
    assert "Avg XP (w/ Prem)" in ov_en

    solo_v2_ctx = {
        "group": {"id": 99, "realm": "asia", "battle_type": "pvp_solo", "is_win": False},
        "battle_time_str": "2026-11-30 20:00 UTC",
        "records": [
            {
                "nickname": "ScoutDD",
                "clan_tag": "YYK",
                "ship_name": "Shimakaze",
                "ship_tier": 10,
                "ship_type": "Destroyer",
                "ship_icon": "",
                "battles_delta": 1,
                "damage_delta": 64000,
                "frags_delta": 1,
                "xp_delta": 2180,
                "base_xp": 2180,
                "spotting_delta": 135000,
                "potential_delta": 480000,
                "planes_delta": 2,
                "hit_ratio": 42.0,
                "pr_int": 980,
                "pr_tier_key": "below_avg",
                "pr_color": "#ea580c",
                "classic_pr_int": 980,
                "impact_pr_int": 2150,
                "impact_pr_tier_key": "unicum",
                "impact_pr_color": "#b832e6",
                "impact_rating": 9.1,
                "impact_rating_color": "#b832e6",
                "signal_tier": "replay_verified",
            }
        ],
        "division_totals": {},
    }
    solo_en = renderer.render_html("match_solo.html", solo_v2_ctx, lang="en")
    assert "Replay Verified" in solo_en
    assert "9.1" in solo_en
    assert "2,150" in solo_en
    assert "980" in solo_en
    assert "Base XP" in solo_en
    assert "480,000" in solo_en


def test_legacy_minimal_overview_without_win_rate_renders_cleanly() -> None:
    settings = Settings()
    i18n = I18n(settings.locales_dir, default_lang="en")
    renderer = CardRenderer(settings, i18n)
    minimal = {
        "view": {
            "nickname": "LegacyPlayer",
            "clan_tag": "",
            "realm": "na",
            "account_id": 42,
            "pvp": {
                "battles": 100,
                "pr": 1500,
                "pr_color": "#42a800",
                "pr_tier_key": "good",
                "pr_next": 50,
                "avg_damage": 65000,
                "avg_frags": 0.9,
                "avg_xp": 1800,
                "avg_planes": 2.0,
                "kd": 1.4,
                "hit_ratio": 31.0,
                "survival_rate": 41.0,
                "win_rate_color": "#42a800",
            },
            "modes": {},
            "class_summary": [],
            "top_ships": [],
        }
    }
    html = renderer.render_html("player_overview.html", minimal, lang="en")
    assert "LegacyPlayer" in html
    assert "1,500" in html
