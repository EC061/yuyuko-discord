"""Economy bonus item names: numeric replay ids → in-game names (Vortex catalog)."""

from __future__ import annotations

from wows_bot.services import econ_items
from wows_bot.services.radar import serialize_player_for_client
from wows_bot.services.replay_results import _econ_source

CATALOG = {
    "status": "ok",
    "data": {
        "4249874352": {"tags": ["boostType_freeExpFactor", "Exterior"], "localization": {"mark": {
            "en": "\"Free XP +2,400%\"", "zh_sg": "“全局经验+2400%”", "zh_cn": "+2400% 全局经验"}}},
        "4284870576": {"tags": ["Exterior", "buyable"], "localization": {"mark": {
            "en": "Bonus Package", "zh_sg": "加成包", "zh_cn": "收益组合"}}},
        "3873877424": {"tags": ["Unit", "stock"], "localization": {"mark": {"en": "SCI Mk V", "zh_sg": "SCI"}}},
    },
}


def test_numeric_sources_become_item_ids() -> None:
    assert _econ_source(4249874352) == "ITEM:4249874352"
    assert _econ_source("4284870576") == "ITEM:4284870576"
    assert _econ_source("FIRST_WIN") == "FIRST_WIN"
    assert _econ_source(True) == "OTHER" and _econ_source(-5) == "OTHER" and _econ_source("x y") == "OTHER"


def test_catalog_parse_keeps_economy_items_with_client_wording() -> None:
    names = econ_items.parse_catalog(CATALOG)
    assert names[4249874352] == {"en": "Free XP +2,400%", "zh": "全局经验+2400%"}
    assert names[4284870576] == {"en": "Bonus Package", "zh": "加成包"}
    assert 3873877424 not in names  # ship modules are not economy items


def test_serializer_attaches_names_for_own_breakdown_only() -> None:
    econ_items._install(econ_items.parse_catalog(CATALOG), 0)  # noqa: SLF001
    bd = {"free_xp": {"bonuses": [{"source": "ITEM:4249874352", "factor": 24.0, "amount": 6192}]},
          "xp": {"bonuses": [{"source": "FIRST_WIN", "factor": 0.5, "amount": 1}]}}
    me = serialize_player_for_client({"team": "friendly", "is_self": True, "earned_breakdown": bd})
    assert me["earned_source_names"] == {"ITEM:4249874352": {"en": "Free XP +2,400%", "zh": "全局经验+2400%"}}
    mate = serialize_player_for_client({"team": "friendly", "is_self": False, "earned_breakdown": bd})
    assert "earned_source_names" not in mate and "earned_breakdown" not in mate


def test_cache_roundtrip(tmp_path) -> None:  # type: ignore[no-untyped-def]
    from wows_bot.db.schema import DatabaseManager

    dbm = DatabaseManager(tmp_path / "c.db").open()
    try:
        econ_items._save(dbm.db, econ_items.parse_catalog(CATALOG))  # noqa: SLF001
        econ_items._install({}, 0)  # noqa: SLF001
        assert econ_items.load_cached(dbm.db) < 5
        assert econ_items.names_for(["ITEM:4284870576"])["ITEM:4284870576"]["zh"] == "加成包"
    finally:
        dbm.close()
