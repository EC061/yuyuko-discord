"""Validator and live WG Vortex catalog generator for festive/Santa season JSON files."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import httpx

CATALOG_DIR = Path(__file__).resolve().parents[1] / "resources" / "festive_catalogs"

# Verified 15.11 (NY2027) Vortex container IDs
VORTEX_CONTAINERS_15_11 = {
    "santas_gift": 3994211248,
    "santas_mega_gift": 3993162672,
    "santas_ultra_gift": 3992114096,
    "golden_gift": 3984774064,
    "battle_forged": 3997356976,
    "veteran_recruiting": 4100117424,
}

# Verified Armory acquisition offers for Santa 15.11 pool ships (keyed by ship_id).
# Ships not listed here default to crate_only=True unless given an offer entry.
ARMORY_OFFERS_15_11: dict[int, dict[str, Any]] = {
    # Rare pool (T10 Coal)
    3760076208: {"armory_coal": 238000, "resource_coupon_eligible": True},  # Álvaro de Bazán
    # Uncommon pool (T8-T9 Coal & Doubloons)
    3750672368: {"armory_coal": 228000, "armory_doubloons": 19300, "resource_coupon_eligible": True, "doubloon_coupon_eligible": True},  # Tulsa
    3761157968: {"armory_coal": 228000, "armory_doubloons": 19300, "resource_coupon_eligible": True, "doubloon_coupon_eligible": True},  # Carnot
    3750672176: {"armory_coal": 228000, "armory_doubloons": 19300, "resource_coupon_eligible": True, "doubloon_coupon_eligible": True},  # Ägir
    3750639408: {"armory_coal": 228000, "armory_doubloons": 19300, "resource_coupon_eligible": True, "doubloon_coupon_eligible": True},  # Z-44
    3750638896: {"armory_coal": 228000, "armory_doubloons": 19300, "resource_coupon_eligible": True, "doubloon_coupon_eligible": True},  # Jäger
    3750639600: {"armory_coal": 228000, "armory_doubloons": 19300, "resource_coupon_eligible": True, "doubloon_coupon_eligible": True},  # Halford
    3741267760: {"armory_coal": 144000, "armory_doubloons": 12800, "resource_coupon_eligible": True, "doubloon_coupon_eligible": True},  # Anhalt
    3750704880: {"armory_coal": 228000, "armory_doubloons": 19300, "resource_coupon_eligible": True, "doubloon_coupon_eligible": True},  # Giuseppe Verdi
    4292818736: {"armory_doubloons": 12800, "doubloon_coupon_eligible": True},  # Tirpitz
    3762173936: {"armory_doubloons": 9400, "doubloon_coupon_eligible": True},  # Kidd
    3730814960: {"armory_doubloons": 14300, "doubloon_coupon_eligible": True},  # Hornet
    3762272208: {"armory_doubloons": 14300, "doubloon_coupon_eligible": True},  # Indomitable
    3762271696: {"armory_doubloons": 14300, "doubloon_coupon_eligible": True},  # Chkalov
    3751196368: {"armory_doubloons": 10300, "doubloon_coupon_eligible": True},  # I-56
    3762206704: {"armory_doubloons": 11300, "doubloon_coupon_eligible": True},  # Wichita
    3762173232: {"armory_doubloons": 9400, "doubloon_coupon_eligible": True},  # Orkan
    3741267408: {"armory_doubloons": 12800, "doubloon_coupon_eligible": True},  # Borodino
    3730782032: {"armory_doubloons": 12800, "doubloon_coupon_eligible": True},  # Flandre
    4076745936: {"armory_doubloons": 9400, "doubloon_coupon_eligible": True},  # Siliwangi
    3730782192: {"armory_doubloons": 12800, "doubloon_coupon_eligible": True},  # Constellation
    3741234640: {"armory_doubloons": 11300, "doubloon_coupon_eligible": True},  # Ochakov
    3741235184: {"armory_doubloons": 11300, "doubloon_coupon_eligible": True},  # Congress
    3730748880: {"armory_doubloons": 11300, "doubloon_coupon_eligible": True},  # Pyotr Bagration
    3761681872: {"armory_doubloons": 10300, "doubloon_coupon_eligible": True},  # S-189
    3761157328: {"armory_doubloons": 19300, "doubloon_coupon_eligible": True},  # Dalian
    4276008656: {"armory_doubloons": 11300, "doubloon_coupon_eligible": True},  # Tone
    3730749392: {"armory_doubloons": 11300, "doubloon_coupon_eligible": True},  # Hampshire
    3762271984: {"armory_doubloons": 14300, "doubloon_coupon_eligible": True},  # Aquila
    3751687984: {"armory_doubloons": 9400, "doubloon_coupon_eligible": True},  # Z-35
    3751687376: {"armory_doubloons": 9400, "doubloon_coupon_eligible": True},  # Fenyang
    3740218576: {"armory_doubloons": 19300, "doubloon_coupon_eligible": True},  # Sun Yat-Sen
    3751720912: {"armory_doubloons": 11300, "doubloon_coupon_eligible": True},  # Tiger '59
    3761682384: {"armory_doubloons": 10300, "doubloon_coupon_eligible": True},  # Alliance
    3762206128: {"armory_doubloons": 11300, "doubloon_coupon_eligible": True},  # Numancia
    3761190192: {"armory_doubloons": 19300, "doubloon_coupon_eligible": True},  # Karl XIV Johan
    3761124656: {"armory_doubloons": 19300, "doubloon_coupon_eligible": True},  # Velos
    3762206672: {"armory_doubloons": 11300, "doubloon_coupon_eligible": True},  # Cheshire
    3761190352: {"armory_doubloons": 19300, "doubloon_coupon_eligible": True},  # Navarin
    3761125136: {"armory_coal": 228000, "armory_doubloons": 19300, "resource_coupon_eligible": True, "doubloon_coupon_eligible": True},  # Groningen
    3761190640: {"armory_coal": 228000, "armory_doubloons": 19300, "resource_coupon_eligible": True, "doubloon_coupon_eligible": True},  # Marco Polo
    # Common pool (T5-T8 Coal & Cheap Doubloons)
    3765319664: {"armory_coal": 38000, "armory_doubloons": 3800, "resource_coupon_eligible": True, "doubloon_coupon_eligible": True},  # Hill
    3765351888: {"armory_coal": 53000, "armory_doubloons": 4300, "resource_coupon_eligible": True, "doubloon_coupon_eligible": True},  # Krasny Krym
    3765384528: {"armory_coal": 53000, "armory_doubloons": 4800, "resource_coupon_eligible": True, "doubloon_coupon_eligible": True},  # Rio de Janeiro
    3764271056: {"armory_coal": 48000, "armory_doubloons": 5300, "resource_coupon_eligible": True, "doubloon_coupon_eligible": True},  # Gallant
    3752736208: {"armory_coal": 83000, "resource_coupon_eligible": True},  # Tashkent '39
    3765319120: {"armory_doubloons": 3800, "doubloon_coupon_eligible": True},  # Okhotnik
    3765352400: {"armory_doubloons": 4300, "doubloon_coupon_eligible": True},  # Exeter
    3764271088: {"armory_doubloons": 5300, "doubloon_coupon_eligible": True},  # Monaghan
    3764270416: {"armory_doubloons": 5300, "doubloon_coupon_eligible": True},  # Juruá
    3764303696: {"armory_doubloons": 5800, "doubloon_coupon_eligible": True},  # De Grasse
    3764303152: {"armory_doubloons": 5800, "doubloon_coupon_eligible": True},  # Elli
    3659445712: {"armory_doubloons": 5800, "doubloon_coupon_eligible": True},  # Admiral Makarov
    3753818064: {"armory_doubloons": 6300, "doubloon_coupon_eligible": True},  # London
    3753817456: {"armory_doubloons": 6300, "doubloon_coupon_eligible": True},  # Mysore
    3764336336: {"armory_doubloons": 6800, "doubloon_coupon_eligible": True},  # Mutsu
    3763222256: {"armory_doubloons": 6800, "doubloon_coupon_eligible": True},  # FR25
    3763221968: {"armory_doubloons": 6800, "doubloon_coupon_eligible": True},  # Leningrad
    3764369232: {"armory_doubloons": 7300, "doubloon_coupon_eligible": True},  # Béarn
    3743364816: {"armory_doubloons": 7800, "doubloon_coupon_eligible": True},  # Ise
    3763255088: {"armory_doubloons": 8300, "doubloon_coupon_eligible": True},  # München
    3763254608: {"armory_doubloons": 8300, "doubloon_coupon_eligible": True},  # Nueve de Julio
    3668883440: {"armory_doubloons": 8300, "doubloon_coupon_eligible": True},  # Boise
    3763255024: {"armory_doubloons": 8300, "doubloon_coupon_eligible": True},  # Duca degli Abruzzi
    3658397424: {"armory_doubloons": 8300, "doubloon_coupon_eligible": True},  # Gorizia
    3752769232: {"armory_doubloons": 8300, "doubloon_coupon_eligible": True},  # Maya
    3752769328: {"armory_doubloons": 8300, "doubloon_coupon_eligible": True},  # Weimar
    3763254992: {"armory_doubloons": 8300, "doubloon_coupon_eligible": True},  # Tokachi
    3763255120: {"armory_doubloons": 8300, "doubloon_coupon_eligible": True},  # Toulon
    3763287760: {"armory_doubloons": 9800, "doubloon_coupon_eligible": True},  # Ashitaka
    3763288016: {"armory_doubloons": 9800, "doubloon_coupon_eligible": True},  # Hood
    3763287888: {"armory_doubloons": 9800, "doubloon_coupon_eligible": True},  # Strasbourg
    3763287408: {"armory_doubloons": 9800, "doubloon_coupon_eligible": True},  # Yukon
    3763287856: {"armory_doubloons": 9800, "doubloon_coupon_eligible": True},  # Scharnhorst
    3731830736: {"armory_doubloons": 9800, "doubloon_coupon_eligible": True},  # Collingwood
    3752802288: {"armory_doubloons": 9800, "doubloon_coupon_eligible": True},  # Florida
    3752802000: {"armory_doubloons": 9800, "doubloon_coupon_eligible": True},  # Hyūga
    3762238928: {"armory_doubloons": 9800, "doubloon_coupon_eligible": True},  # Poltava
    3553572848: {"armory_doubloons": 9800, "doubloon_coupon_eligible": True},  # California
    3543087056: {"armory_doubloons": 9800, "doubloon_coupon_eligible": True},  # Rodney
    3720296272: {"armory_doubloons": 12800, "doubloon_coupon_eligible": True},  # Picardie
    3542071248: {"armory_doubloons": 14300, "doubloon_coupon_eligible": True},  # Theseus
    4264441840: {"armory_doubloons": 5300, "doubloon_coupon_eligible": True},  # Sims
    3763222224: {"armory_doubloons": 6800, "doubloon_coupon_eligible": True},  # Yūdachi
    3763255280: {"armory_doubloons": 7800, "doubloon_coupon_eligible": True},  # Indianapolis
    4288591856: {"armory_doubloons": 9300, "doubloon_coupon_eligible": True},  # Atlanta
}

_SHIP_TYPE_TAGS = ("Battleship", "Cruiser", "Destroyer", "AirCarrier", "Submarine")


def _extract_vortex_ship_meta(sid: int, vortex_map: dict[str, Any], fallback_title: str = "") -> dict[str, Any]:
    v = vortex_map.get(str(sid)) or {}
    loc = v.get("localization") or {}
    short = loc.get("shortmark") or {}
    mark = loc.get("mark") or {}
    name_en = str(short.get("en") or mark.get("en") or fallback_title or f"Ship-{sid}")
    name_zh = str(short.get("zh_sg") or mark.get("zh_sg") or short.get("zh_cn") or name_en)
    tags = v.get("tags") or []
    stype = next((t for t in _SHIP_TYPE_TAGS if t in tags), "Cruiser")
    icons = v.get("icons") or {}
    small = str(icons.get("small") or "").lstrip("/")
    icon_small = f"https://wows-gloss-icons.wgcdn.co/icons/{small}" if small and not small.startswith("gui/") else ""
    return {
        "name_en": name_en,
        "name_zh": name_zh,
        "tier": int(v.get("level") or 0),
        "ship_type": stype,
        "nation": str(v.get("nation") or ""),
        "icon_small": icon_small,
    }


def build_15_11_from_vortex() -> dict[str, Any]:
    """Fetch official WG Vortex 15.11 lootbox definitions and build a validated season catalog."""
    with httpx.Client(timeout=25.0, headers={"User-Agent": "wows-stats-police/1.0"}) as client:
        veh = client.get("https://vortex.worldofwarships.com/api/encyclopedia/en/vehicles/").json()["data"]
        lb_gift = client.get(f"https://vortex.worldofwarships.com/api/get_lootbox/en/{VORTEX_CONTAINERS_15_11['santas_gift']}/").json()["data"]
        lb_mega = client.get(f"https://vortex.worldofwarships.com/api/get_lootbox/en/{VORTEX_CONTAINERS_15_11['santas_mega_gift']}/").json()["data"]
        lb_ultra = client.get(f"https://vortex.worldofwarships.com/api/get_lootbox/en/{VORTEX_CONTAINERS_15_11['santas_ultra_gift']}/").json()["data"]
        lb_golden = client.get(f"https://vortex.worldofwarships.com/api/get_lootbox/en/{VORTEX_CONTAINERS_15_11['golden_gift']}/").json()["data"]
        lb_bf = client.get(f"https://vortex.worldofwarships.com/api/get_lootbox/en/{VORTEX_CONTAINERS_15_11['battle_forged']}/").json()["data"]
        lb_vet = client.get(f"https://vortex.worldofwarships.com/api/get_lootbox/en/{VORTEX_CONTAINERS_15_11['veteran_recruiting']}/").json()["data"]

    fallback_ships: dict[str, dict[str, Any]] = {}

    def _build_pool_entries(rewards: list[dict[str, Any]]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for rw in rewards:
            sid = int(rw["id"])
            title = str((rw.get("additionalData") or {}).get("title") or "")
            fallback_ships[str(sid)] = _extract_vortex_ship_meta(sid, veh, title)
            offer = ARMORY_OFFERS_15_11.get(sid) or {}
            has_direct = any(
                offer.get(k) is not None
                for k in ("armory_coal", "armory_doubloons", "armory_steel", "armory_free_xp", "armory_rb")
            )
            out.append(
                {
                    "ship_id": sid,
                    "armory_coal": offer.get("armory_coal"),
                    "armory_doubloons": offer.get("armory_doubloons"),
                    "armory_steel": offer.get("armory_steel"),
                    "armory_free_xp": offer.get("armory_free_xp"),
                    "armory_rb": offer.get("armory_rb"),
                    "resource_coupon_eligible": bool(offer.get("resource_coupon_eligible", False)),
                    "doubloon_coupon_eligible": bool(offer.get("doubloon_coupon_eligible", False)),
                    "crate_only": not has_direct,
                }
            )
        return out

    vr = lb_mega["slots"][0]["valuableRewards"]
    santa_pools = {
        "rare": _build_pool_entries(vr["list1"]["rewards"]),
        "uncommon": _build_pool_entries(vr["list2"]["rewards"]),
        "common": _build_pool_entries(vr["list3"]["rewards"]),
    }

    golden_std_ids: list[int] = []
    golden_g_ids: list[int] = []
    for lk, target in (("list1", golden_std_ids), ("list2", golden_g_ids)):
        for rw in (lb_golden["slots"][0]["valuableRewards"].get(lk) or {}).get("rewards", []):
            sid = int(rw["id"])
            title = str((rw.get("additionalData") or {}).get("title") or "")
            fallback_ships[str(sid)] = _extract_vortex_ship_meta(sid, veh, title)
            target.append(sid)

    bf_ship_id = 3298768880
    bf_ship_title = "New Jersey BF"
    for slot in lb_bf.get("slots") or []:
        for lv in (slot.get("valuableRewards") or {}).values():
            for rw in lv.get("rewards") or []:
                bf_ship_id = int(rw["id"])
                bf_ship_title = str((rw.get("additionalData") or {}).get("title") or bf_ship_title)
                break
    fallback_ships[str(bf_ship_id)] = _extract_vortex_ship_meta(bf_ship_id, veh, bf_ship_title)
    bf_comp_steel = int((lb_bf.get("filler") or {}).get("amount") or 2500)
    golden_filler = lb_golden.get("filler") or {}
    golden_dup_steel = int(golden_filler["amount"]) if golden_filler.get("type") == "steel" else 1250

    vet_ids: list[int] = []
    for rw in (lb_vet["slots"][0]["valuableRewards"].get("list1") or {}).get("rewards", []):
        sid = int(rw["id"])
        title = str((rw.get("additionalData") or {}).get("title") or "")
        fallback_ships[str(sid)] = _extract_vortex_ship_meta(sid, veh, title)
        vet_ids.append(sid)

    catalog: dict[str, Any] = {
        "schema_version": 2,
        "season_id": "15.11",
        "patch": "15.11",
        "title_zh": "15.11 圣诞扫雪与礼物船池",
        "title_en": "Update 15.11 Snowflakes & Santa's Gifts",
        "starts_at": "2026-12-01T00:00:00Z",
        "ends_at": "2027-01-15T00:00:00Z",
        "rollover_rule": "proportional",
        "sources": {
            "vortex_santas_gift": VORTEX_CONTAINERS_15_11["santas_gift"],
            "vortex_santas_mega_gift": VORTEX_CONTAINERS_15_11["santas_mega_gift"],
            "vortex_santas_ultra_gift": VORTEX_CONTAINERS_15_11["santas_ultra_gift"],
            "vortex_golden_gift": VORTEX_CONTAINERS_15_11["golden_gift"],
            "vortex_battle_forged": VORTEX_CONTAINERS_15_11["battle_forged"],
            "vortex_veteran_recruiting": VORTEX_CONTAINERS_15_11["veteran_recruiting"],
        },
        "currencies": {
            "USD": {"symbol": "$", "minor_unit_exponent": 2, "reference_doubloon_pack": {"doubloons": 25000, "price_minor": 9999}},
            "EUR": {"symbol": "€", "minor_unit_exponent": 2, "reference_doubloon_pack": {"doubloons": 25000, "price_minor": 8999}},
            "CNY": {"symbol": "¥", "minor_unit_exponent": 2, "reference_doubloon_pack": {"doubloons": 25000, "price_minor": 69800}},
            "JPY": {"symbol": "¥", "minor_unit_exponent": 0, "reference_doubloon_pack": {"doubloons": 25000, "price_minor": 14800}},
        },
        "birthday_coupon": {
            "max_bonus_doubloons": 75000,
            "bonus_multiplier": 1.0,
            "validity_days": 14,
            "doubloon_topup_enabled": True,
        },
        "coupons": {
            "resource_ship_discount_pct": 25,
            "doubloon_ship_discount_pct": 25,
            "steel_to_coal_ratio": 10,
        },
        "tech_tree_estimates": {
            "tier_credit_costs": {
                "5": 1700000,
                "6": 3300000,
                "7": 6200000,
                "8": 9500000,
                "9": 14500000,
                "10": 19500000,
            },
            "rb_reset_presets": {
                "harugumo_line": {
                    "name_en": "IJN Harugumo Line (Lowest FXP)",
                    "name_zh": "日驱春云线（研发局最低全局）",
                    "fxp_cost": 676390,
                    "credit_cost_repurchase": 45000000,
                    "base_rp": 10200,
                    "double_bonus_rp": 20400,
                    "affected_tiers": [5, 6, 7, 8, 9, 10],
                }
            },
        },
        "snowflakes": {
            "tier_rewards": {
                "5": {"resource": "coal", "amount": 700},
                "6": {"resource": "coal", "amount": 750},
                "7": {"resource": "coal", "amount": 800},
                "8": {"resource": "steel", "amount": 70},
                "9": {"resource": "steel", "amount": 80},
                "10": {"resource": "festive_tokens", "amount": 1},
                "11": {"resource": "steel", "amount": 200},
            },
            "clan_bonuses": {
                "coal_pct_options": [0, 5, 7, 10],
                "steel_pct_options": [0, 5, 7, 10],
                "rp_pct_options": [0, 1, 3, 5],
            },
            "fast_clear": {
                "base_xp_per_trigger": 1000,
                "port_size_brackets": [
                    {"min_ships": 0, "extra_clears": 1},
                    {"min_ships": 25, "extra_clears": 2},
                    {"min_ships": 50, "extra_clears": 3},
                    {"min_ships": 100, "extra_clears": 4},
                    {"min_ships": 200, "extra_clears": 5},
                    {"min_ships": 400, "extra_clears": 6},
                    {"min_ships": 600, "extra_clears": 7},
                ],
            },
            "token_exchanges": [
                {"id": "santas_mega_gift", "cost_tokens": 5, "reward_type": "container", "container_id": "santas_mega_gift", "amount": 1, "limit": None},
                {"id": "santas_gift", "cost_tokens": 1, "reward_type": "container", "container_id": "santas_gift", "amount": 1, "limit": None},
                {"id": "credits_375k", "cost_tokens": 1, "reward_type": "credits", "container_id": None, "amount": 375000, "limit": None},
            ],
        },
        "containers": {
            "santas_gift": {
                "vortex_id": VORTEX_CONTAINERS_15_11["santas_gift"],
                "name_zh": "圣诞老人的礼物补给箱",
                "name_en": "Santa's Gift",
                "guaranteed_ship_at": int(lb_gift["savePoint"]),
                "duplicate_compensation": {"resource": "steel", "amount": int(lb_gift["filler"]["amount"])},
                "doubloon_bundles": [
                    {"id": "gift_1", "count": 1, "doubloons": 250, "discount_pct": 0},
                    {"id": "gift_5", "count": 5, "doubloons": 1125, "discount_pct": 10},
                    {"id": "gift_20", "count": 20, "doubloons": 4500, "discount_pct": 10},
                ],
                "cash_bundles": [
                    {
                        "id": "gift_cash_1",
                        "count": 1,
                        "doubloon_equivalent": 250,
                        "birthday_eligible_currencies": [],
                        "prices_minor": {"USD": 100, "EUR": 90, "CNY": 700, "JPY": 150},
                    },
                    {
                        "id": "gift_cash_20",
                        "count": 20,
                        "doubloon_equivalent": 4500,
                        "birthday_eligible_currencies": [],
                        "prices_minor": {"USD": 1800, "EUR": 1620, "CNY": 12600, "JPY": 2700},
                    },
                ],
                "slots": [
                    {
                        "slot_index": 0,
                        "is_primary": True,
                        "outcomes": [
                            {"type": "ship_pool", "pool": "common", "weight_bp": 200},
                            {"type": "ship_pool", "pool": "uncommon", "weight_bp": 40},
                            {"type": "ship_pool", "pool": "rare", "weight_bp": 10},
                            {"type": "container", "container_id": "golden_gift", "amount": 1, "weight_bp": 100},
                            {"type": "resource", "resource": "doubloons", "amount": 500, "weight_bp": 500},
                            {"type": "resource", "resource": "coal", "amount": 2500, "weight_bp": 700},
                            {"type": "resource", "resource": "credits", "amount": 400000, "weight_bp": 1000},
                            {"type": "resource", "resource": "premium_days", "amount": 30, "weight_bp": 100},
                            {"type": "resource", "resource": "other", "amount": 1, "weight_bp": 7350},
                        ],
                    }
                ],
            },
            "santas_mega_gift": {
                "vortex_id": VORTEX_CONTAINERS_15_11["santas_mega_gift"],
                "name_zh": "圣诞老人的超级礼物补给箱",
                "name_en": "Santa's Mega Gift",
                "guaranteed_ship_at": int(lb_mega["savePoint"]),
                "duplicate_compensation": {"resource": "steel", "amount": int(lb_mega["filler"]["amount"])},
                "doubloon_bundles": [
                    {"id": "mega_1", "count": 1, "doubloons": 1250, "discount_pct": 0},
                    {"id": "mega_5", "count": 5, "doubloons": 5625, "discount_pct": 10},
                    {"id": "mega_20", "count": 20, "doubloons": 18750, "discount_pct": 25},
                ],
                "cash_bundles": [
                    {
                        "id": "mega_cash_1",
                        "count": 1,
                        "doubloon_equivalent": 1250,
                        "birthday_eligible_currencies": [],
                        "prices_minor": {"USD": 500, "EUR": 450, "CNY": 3500, "JPY": 750},
                    },
                    {
                        "id": "mega_cash_5",
                        "count": 5,
                        "doubloon_equivalent": 5625,
                        "birthday_eligible_currencies": [],
                        "prices_minor": {"USD": 2250, "EUR": 2025, "CNY": 15750, "JPY": 3350},
                    },
                    {
                        "id": "mega_cash_20",
                        "count": 20,
                        "doubloon_equivalent": 18750,
                        "birthday_eligible_currencies": [],
                        "prices_minor": {"USD": 7500, "EUR": 6750, "CNY": 52500, "JPY": 11200},
                    },
                ],
                "slots": [
                    {
                        "slot_index": 0,
                        "is_primary": True,
                        "outcomes": [
                            {"type": "ship_pool", "pool": "common", "weight_bp": 1200},
                            {"type": "ship_pool", "pool": "uncommon", "weight_bp": 300},
                            {"type": "ship_pool", "pool": "rare", "weight_bp": 100},
                            {"type": "container", "container_id": "golden_gift", "amount": 1, "weight_bp": 1000},
                            {"type": "resource", "resource": "doubloons", "amount": 2500, "weight_bp": 500},
                            {"type": "resource", "resource": "coal", "amount": 12500, "weight_bp": 800},
                            {"type": "resource", "resource": "credits", "amount": 2250000, "weight_bp": 1000},
                            {"type": "resource", "resource": "premium_days", "amount": 180, "weight_bp": 100},
                            {"type": "resource", "resource": "other", "amount": 1, "weight_bp": 5000},
                        ],
                    }
                ],
            },
            "santas_ultra_gift": {
                "vortex_id": VORTEX_CONTAINERS_15_11["santas_ultra_gift"],
                "name_zh": "圣诞老人的终极礼物补给箱",
                "name_en": "Santa's Ultra Gift",
                "guaranteed_ship_at": int(lb_ultra["savePoint"]),
                "duplicate_compensation": {"resource": "steel", "amount": int(lb_ultra["filler"]["amount"])},
                "doubloon_bundles": [],
                "cash_bundles": [
                    {
                        "id": "ultra_cash_1",
                        "count": 1,
                        "doubloon_equivalent": 2500,
                        "birthday_eligible_currencies": [],
                        "prices_minor": {"USD": 1000, "EUR": 900, "CNY": 7000, "JPY": 1500},
                    },
                    {
                        "id": "ultra_cash_5",
                        "count": 5,
                        "doubloon_equivalent": 11250,
                        "birthday_eligible_currencies": [],
                        "prices_minor": {"USD": 4500, "EUR": 4050, "CNY": 31500, "JPY": 6700},
                    },
                    {
                        "id": "ultra_cash_20",
                        "count": 20,
                        "doubloon_equivalent": 37500,
                        "birthday_eligible_currencies": [],
                        "prices_minor": {"USD": 15000, "EUR": 13500, "CNY": 105000, "JPY": 22400},
                    },
                ],
                "slots": [
                    {
                        "slot_index": 0,
                        "is_primary": True,
                        "outcomes": [
                            {"type": "ship_pool", "pool": "common", "weight_bp": 2000},
                            {"type": "ship_pool", "pool": "uncommon", "weight_bp": 900},
                            {"type": "ship_pool", "pool": "rare", "weight_bp": 300},
                            {"type": "container", "container_id": "golden_gift", "amount": 1, "weight_bp": 2000},
                            {"type": "resource", "resource": "coal", "amount": 6000, "weight_bp": 4000},
                            {"type": "resource", "resource": "doubloons", "amount": 2500, "weight_bp": 500},
                            {"type": "resource", "resource": "premium_days", "amount": 180, "weight_bp": 300},
                        ],
                    },
                    {
                        "slot_index": 1,
                        "is_primary": False,
                        "outcomes": [
                            {"type": "resource", "resource": "other", "amount": 6, "weight_bp": 10000},
                        ],
                    },
                    {
                        "slot_index": 2,
                        "is_primary": False,
                        "outcomes": [
                            {"type": "resource", "resource": "doubloons", "amount": 2500, "weight_bp": 500},
                            {"type": "resource", "resource": "coal", "amount": 6000, "weight_bp": 1400},
                            {"type": "resource", "resource": "other", "amount": 37500, "weight_bp": 8100},
                        ],
                    },
                ],
            },
        },
        "nested_containers": {
            "golden_gift": {
                "vortex_id": VORTEX_CONTAINERS_15_11["golden_gift"],
                "name_zh": "金色礼物补给箱",
                "name_en": "Golden Gift",
                "guaranteed_ship_at": int(lb_golden["savePoint"]),
                "duplicate_compensation": {"resource": "steel", "amount": golden_dup_steel},
                "exhaustion_branch": {
                    "vortex_id": VORTEX_CONTAINERS_15_11["battle_forged"],
                    "name_en": "Battle Forged",
                    "name_zh": "战火锻造补给箱",
                    "ship_name_en": bf_ship_title,
                    "ship_id": bf_ship_id,
                    "pity_threshold": int(lb_bf.get("savePoint") or 3),
                    "ship_drop_bp": 5000,
                    "compensation_steel": bf_comp_steel,
                    "slots": [
                        {
                            "slot_index": 0,
                            "is_primary": True,
                            "outcomes": [
                                {"type": "bf_ship", "weight_bp": 5000},
                                {"type": "resource", "resource": "research_points", "amount": 10000, "weight_bp": 2500},
                                {"type": "resource", "resource": "steel", "amount": 5000, "weight_bp": 2500},
                            ],
                        }
                    ],
                },
                "ship_groups": {
                    "standard": {"weight_bp": 9999, "ship_ids": golden_std_ids},
                    "golden": {"weight_bp": 1, "ship_ids": golden_g_ids},
                },
                "slots": [
                    {
                        "slot_index": 0,
                        "is_primary": True,
                        "outcomes": [
                            {"type": "nested_ship_group", "group": "standard", "weight_bp": 1000},
                            {"type": "resource", "resource": "steel", "amount": 3000, "weight_bp": 1000},
                            {"type": "resource", "resource": "research_points", "amount": 3750, "weight_bp": 2000},
                            {"type": "resource", "resource": "other", "amount": 7, "weight_bp": 6000},
                        ],
                    }
                ],
            }
        },
        "stochastic_containers": {
            "veteran_recruiting": {
                "vortex_id": VORTEX_CONTAINERS_15_11["veteran_recruiting"],
                "name_zh": "老兵招募站补给箱",
                "name_en": "Veteran Recruiting Station",
                "cost_community_tokens": 3000,
                "ship_drop_bp": 400,
                "ship_ids": vet_ids,
                "duplicate_compensation": {"resource": "doubloons", "amount": 1000},
            }
        },
        "santa_pools": santa_pools,
        "fallback_ships": fallback_ships,
    }
    return catalog


def validate_catalog(data: dict[str, Any]) -> list[str]:
    """Return list of validation errors (empty = valid)."""
    errors: list[str] = []
    if int(data.get("schema_version") or 0) < 2:
        errors.append("schema_version must be >= 2")

    currencies = data.get("currencies") or {}
    for code in ("USD", "EUR", "CNY", "JPY"):
        if code not in currencies:
            errors.append(f"missing currency config: {code}")
        else:
            exp = currencies[code].get("minor_unit_exponent")
            expected_exp = 0 if code == "JPY" else 2
            if exp != expected_exp:
                errors.append(f"currency {code} minor_unit_exponent must be {expected_exp}, got {exp}")

    pools = data.get("santa_pools") or {}
    seen_ids: dict[int, str] = {}
    for pname in ("rare", "uncommon", "common"):
        entries = pools.get(pname)
        if not isinstance(entries, list) or not entries:
            errors.append(f"santa_pools.{pname} must be a non-empty list")
            continue
        for item in entries:
            sid = int(item.get("ship_id") or 0)
            if sid <= 0:
                errors.append(f"invalid ship_id in {pname}: {item}")
                continue
            if sid in seen_ids:
                errors.append(f"duplicate ship_id {sid} across {seen_ids[sid]} and {pname}")
            seen_ids[sid] = pname
            if item.get("crate_only") and any(
                item.get(k) is not None
                for k in ("armory_coal", "armory_doubloons", "armory_steel", "armory_free_xp", "armory_rb")
            ):
                errors.append(f"ship {sid} marked crate_only=True but has Armory price")
            if item.get("resource_coupon_eligible") and not (item.get("armory_coal") or item.get("armory_steel")):
                errors.append(f"ship {sid} resource_coupon_eligible without Coal/Steel price")
            if item.get("doubloon_coupon_eligible") and not item.get("armory_doubloons"):
                errors.append(f"ship {sid} doubloon_coupon_eligible without Doubloon price")

    valid_outcome_types = {"ship_pool", "container", "resource", "nested_ship_group", "bf_ship"}
    nested_containers = data.get("nested_containers") or {}

    def _validate_slots(owner_name: str, slots: Any) -> None:
        if not isinstance(slots, list) or not slots:
            errors.append(f"{owner_name}: slots must be a non-empty list")
            return
        for s_idx, slot in enumerate(slots):
            outcomes = slot.get("outcomes") if isinstance(slot, dict) else None
            if not isinstance(outcomes, list) or not outcomes:
                errors.append(f"{owner_name} slot {s_idx}: outcomes must be a non-empty list")
                continue
            total_bp = 0
            for out in outcomes:
                if not isinstance(out, dict):
                    errors.append(f"{owner_name} slot {s_idx}: outcome must be dict")
                    continue
                otype = out.get("type")
                if otype not in valid_outcome_types:
                    errors.append(f"{owner_name} slot {s_idx}: invalid outcome type {otype!r}")
                w = out.get("weight_bp")
                if not isinstance(w, int) or isinstance(w, bool) or w < 0:
                    errors.append(f"{owner_name} slot {s_idx}: weight_bp must be nonnegative int, got {w!r}")
                    continue
                total_bp += w
                if otype == "ship_pool" and out.get("pool") not in ("rare", "uncommon", "common"):
                    errors.append(f"{owner_name} slot {s_idx}: invalid ship_pool {out.get('pool')!r}")
                if otype == "container" and out.get("container_id") not in nested_containers:
                    errors.append(f"{owner_name} slot {s_idx}: unknown nested container {out.get('container_id')!r}")
            if total_bp != 10000:
                errors.append(f"{owner_name} slot {slot.get('slot_index', s_idx)} weights sum to {total_bp}, expected 10000")

    containers = data.get("containers") or {}
    for cid in ("santas_gift", "santas_mega_gift", "santas_ultra_gift"):
        c = containers.get(cid)
        if not isinstance(c, dict):
            errors.append(f"missing container {cid}")
            continue
        if int(c.get("guaranteed_ship_at") or 0) < 1:
            errors.append(f"{cid}: guaranteed_ship_at must be >= 1")
        _validate_slots(cid, c.get("slots"))
        for bundle in c.get("cash_bundles") or []:
            prices = bundle.get("prices_minor") or {}
            for code in ("USD", "EUR", "CNY", "JPY"):
                if code not in prices or int(prices[code]) <= 0:
                    errors.append(f"{cid} bundle {bundle.get('id')} missing positive {code} price")

    nested = nested_containers.get("golden_gift")
    if not isinstance(nested, dict):
        errors.append("missing nested_containers.golden_gift")
    else:
        if int(nested.get("guaranteed_ship_at") or 0) < 1:
            errors.append("golden_gift: guaranteed_ship_at must be >= 1")
        groups = nested.get("ship_groups") or {}
        for gname in ("standard", "golden"):
            grp = groups.get(gname)
            if not isinstance(grp, dict) or not grp.get("ship_ids"):
                errors.append(f"golden_gift: ship_groups.{gname} must have non-empty ship_ids")
        _validate_slots("golden_gift", nested.get("slots"))
        bf = nested.get("exhaustion_branch")
        if isinstance(bf, dict):
            if int(bf.get("pity_threshold") or 0) < 1:
                errors.append("golden_gift.exhaustion_branch: pity_threshold must be >= 1")
            if bf.get("slots") is not None:
                _validate_slots("battle_forged", bf.get("slots"))

    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate or regenerate festive season catalogs")
    parser.add_argument("--season", default="15.11")
    parser.add_argument("--build-from-vortex", action="store_true")
    args = parser.parse_args(argv)

    CATALOG_DIR.mkdir(parents=True, exist_ok=True)
    target = CATALOG_DIR / f"{args.season}.json"

    if args.build_from_vortex:
        data = build_15_11_from_vortex()
        errs = validate_catalog(data)
        if errs:
            for e in errs:
                print(f"ERROR: {e}", file=sys.stderr)
            return 1
        target.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        index_path = CATALOG_DIR / "index.json"
        index_path.write_text(
            json.dumps({"default_season": args.season, "seasons": [args.season]}, indent=2) + "\n",
            encoding="utf-8",
        )
        total_ships = sum(len(v) for v in data["santa_pools"].values())
        print(f"Generated {target} ({total_ships} Santa ships, validated OK)")
        return 0

    if not target.exists():
        print(f"ERROR: catalog not found: {target}", file=sys.stderr)
        return 1
    data = json.loads(target.read_text(encoding="utf-8"))
    errs = validate_catalog(data)
    if errs:
        for e in errs:
            print(f"ERROR: {e}", file=sys.stderr)
        return 1
    total_ships = sum(len(v) for v in data["santa_pools"].values())
    print(f"Catalog {args.season} valid ({total_ships} Santa ships)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
