"""Three-layer Ship Capability & Archetype resolver (WG specs + curated overrides + arena loadout)."""

from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

from wows_bot.db.repository import ShipMeta

OVERRIDES_PATH = Path(__file__).resolve().parents[1] / "resources" / "ship_archetypes_overrides.json"
_PREFIX_STRIP_RE = re.compile(r"^\[[^\]]+\]\s*")
_ROMAN_SUFFIX_RE = re.compile(r"\s+(b|black|clr|arp|al|azur lane)$", re.IGNORECASE)

ROLE_LABELS: dict[str, tuple[str, str]] = {
    "ap_specialist_cl": ("纯AP轻巡", "AP-Specialist CL"),
    "radar_cl": ("雷达轻巡", "Radar CL"),
    "radar_heavy_ca": ("雷达重巡", "Radar Heavy Cruiser"),
    "heavy_tank_ca": ("重甲突击重巡", "Heavy Tank Cruiser"),
    "sap_kiter_ca": ("SAP拖刀重巡", "SAP Kiting Cruiser"),
    "airstrike_heavy_ca": ("空袭重巡", "Airstrike Heavy Cruiser"),
    "large_cruiser": ("大型巡洋舰", "Large Cruiser"),
    "smoke_cl": ("拉烟轻巡", "Smoke CL"),
    "open_water_kiter_cl": ("公海拖刀轻巡", "Open-Water Kiting CL"),
    "torpboat_aa_dd": ("雷击防空驱逐", "AA Torpedo DD"),
    "gunboat_dd": ("炮击驱逐舰", "Gunboat DD"),
    "torpboat_dd": ("雷击驱逐舰", "Torpedo DD"),
    "ap_gunboat_dd": ("AP炮驱", "AP Gunboat DD"),
    "hybrid_dd": ("全能驱逐舰", "Hybrid DD"),
    "sniper_bb": ("狙击战列舰", "Sniper BB"),
    "secondary_brawler_bb": ("副炮突击战列", "Secondary Brawler BB"),
    "he_kiter_bb": ("HE拉扯战列", "HE Kiting BB"),
    "battlecruiser_bb": ("战列巡洋舰", "Battlecruiser"),
    "brawler_hybrid_bb": ("全能突击战列", "Brawler Hybrid BB"),
    "sap_bb": ("SAP重击战列", "SAP Battleship"),
    "all_rounder_bb": ("全能战列舰", "All-Rounder BB"),
    "support_cruiser": ("支援巡洋舰", "Support Cruiser"),
    "mainline_bb": ("主力战列舰", "Mainline BB"),
    "strike_cv": ("打击航母", "Strike CV"),
    "submarine": ("潜艇", "Submarine"),
}

CLASS_LABELS: dict[str, tuple[str, str]] = {
    "Destroyer": ("驱逐舰", "Destroyer"),
    "Cruiser": ("巡洋舰", "Cruiser"),
    "Battleship": ("战列舰", "Battleship"),
    "AirCarrier": ("航空母舰", "Aircraft Carrier"),
    "Submarine": ("潜艇", "Submarine"),
}


@dataclass(frozen=True, slots=True)
class ResolvedShipProfile:
    ship_id: int
    name_en: str
    name_zh: str
    tier: int
    ship_type: str
    nation: str
    primary_role: str
    equipped_capabilities: tuple[str, ...] = field(default_factory=tuple)
    anti_capabilities: tuple[str, ...] = field(default_factory=tuple)
    unknown_slots: tuple[str, ...] = field(default_factory=tuple)
    playstyle_zh: str = ""
    playstyle_en: str = ""

    def display_name(self, lang: str) -> str:
        return self.name_zh if lang == "zh" and self.name_zh else self.name_en

    def playstyle(self, lang: str) -> str:
        return self.playstyle_zh if lang == "zh" and self.playstyle_zh else self.playstyle_en

    def role_label(self, lang: str) -> str:
        """Localized human-readable role label (never exposes raw snake_case slugs)."""
        pair = ROLE_LABELS.get(self.primary_role) or CLASS_LABELS.get(self.ship_type)
        if pair is not None:
            return pair[0] if lang == "zh" else pair[1]
        return "战舰" if lang == "zh" else "Warship"

    def to_fact_dict(self, lang: str) -> dict[str, Any]:
        return {
            "name": self.display_name(lang),
            "tier": self.tier,
            "class": self.ship_type,
            "nation": self.nation,
            "primary_role": self.primary_role,
            "equipped_capabilities": list(self.equipped_capabilities),
            "anti_capabilities": list(self.anti_capabilities),
            "unknown_slots": list(self.unknown_slots),
            "playstyle_note": self.playstyle(lang),
        }


@lru_cache(maxsize=1)
def load_archetype_overrides() -> dict[str, Any]:
    if not OVERRIDES_PATH.exists():
        return {"ships_by_name": {}, "class_defaults": {}}
    return json.loads(OVERRIDES_PATH.read_text(encoding="utf-8"))


def _canonical_ship_name(name_en: str) -> str:
    cleaned = _PREFIX_STRIP_RE.sub("", (name_en or "").strip())
    cleaned = _ROMAN_SUFFIX_RE.sub("", cleaned).strip().lower()
    # Normalize diacritics (e.g. Småland -> smaland, Kléber -> kleber, San Martín -> san martin)
    decomposed = unicodedata.normalize("NFKD", cleaned.replace("ł", "l"))
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def resolve_ship_profile(
    ship: ShipMeta | None,
    *,
    ship_id: int = 0,
    ship_name_en: str = "",
    ship_name_zh: str = "",
    tier: int = 0,
    ship_type: str = "",
    nation: str = "",
    stored_profile: dict[str, Any] | None = None,
    equipped_consumables: list[str] | tuple[str, ...] | None = None,
) -> ResolvedShipProfile:
    """Resolve a ship's tactical capabilities, anti-capabilities, and optional-slot state.

    Layer 1: Stored WG default_profile / Vortex snapshot (if synced in `ship_profiles`).
    Layer 2: Curated `ship_archetypes_overrides.json` (load-bearing for gimmicks & consumables).
    Layer 3: Per-match replay arena-state `equipped_consumables` overlay (resolves smoke vs radar).
    """
    sid = ship.ship_id if ship else int(ship_id or 0)
    n_en = (ship.name_en if ship else ship_name_en) or f"Ship-{sid}"
    n_zh = (ship.name_zh if ship else ship_name_zh) or n_en
    s_tier = ship.tier if ship else int(tier or 0)
    s_type = (ship.ship_type if ship else ship_type) or "Cruiser"
    s_nation = (ship.nation if ship else nation) or ""

    overrides = load_archetype_overrides()
    ships_by_name: dict[str, Any] = overrides.get("ships_by_name") or {}
    class_defaults: dict[str, Any] = overrides.get("class_defaults") or {}

    canon = _canonical_ship_name(n_en)
    base = ships_by_name.get(canon) or stored_profile or class_defaults.get(s_type) or {}

    primary_role = str(base.get("primary_role") or f"generic_{s_type.lower()}")
    caps: list[str] = list(base.get("fixed_capabilities") or base.get("capabilities") or [])
    anti_caps: list[str] = list(base.get("anti_capabilities") or [])
    optional_slots: dict[str, list[str]] = dict(base.get("optional_slots") or {})
    unknown_slots: list[str] = []

    equipped_set = {str(c).strip().lower() for c in (equipped_consumables or []) if str(c).strip()}
    for _slot_name, options in optional_slots.items():
        if not options:
            continue
        matched = [opt for opt in options if opt.lower() in equipped_set]
        if matched:
            for opt in matched:
                if opt not in caps:
                    caps.append(opt)
            for opt in options:
                if opt not in matched:
                    neg = f"no_{opt}_equipped"
                    if neg not in anti_caps:
                        anti_caps.append(neg)
        elif len(options) > 1:
            # Ambiguous slot without arena-state loadout: explicitly mark unknown so Grounding Gate
            # forbids advice assuming either option (e.g. never tell a Radar Minotaur to use smoke).
            unknown_slots.append("_or_".join(options))

    playstyle_zh = str(base.get("playstyle_zh") or "")
    playstyle_en = str(base.get("playstyle_en") or "")

    return ResolvedShipProfile(
        ship_id=sid,
        name_en=n_en,
        name_zh=n_zh,
        tier=s_tier,
        ship_type=s_type,
        nation=s_nation,
        primary_role=primary_role,
        equipped_capabilities=tuple(dict.fromkeys(caps)),
        anti_capabilities=tuple(dict.fromkeys(anti_caps)),
        unknown_slots=tuple(dict.fromkeys(unknown_slots)),
        playstyle_zh=playstyle_zh,
        playstyle_en=playstyle_en,
    )
