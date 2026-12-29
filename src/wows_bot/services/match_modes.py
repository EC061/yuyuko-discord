"""Battle types as the game client names them (`matchGroup`)."""

from __future__ import annotations

_RANDOM_GROUPS = frozenset({"pvp", "random", "pvp_solo", "pvp_div2", "pvp_div3"})
_RANKED_GROUPS = frozenset({"ranked", "rank", "rank_solo", "ranked_solo"})
_COOP_GROUPS = frozenset({"cooperative", "coop", "pve"})


def normalize_match_bucket(match_group: str | None) -> tuple[str | None, str | None]:
    """Map WoWS `tempArenaInfo.json` matchGroup -> (stats_bucket, wg_extra_param).

    Returns (None, None) for unsupported modes (Clan Battles, Brawls, Events, Ops).
    """
    mg = (match_group or "").strip().lower()
    if mg in _RANDOM_GROUPS:
        return "pvp", None
    if mg in _RANKED_GROUPS:
        return "rank_solo", "rank_solo"
    if mg in _COOP_GROUPS:
        return "pve", "pve"
    return None, None


def is_random(match_group: str | None) -> bool:
    return normalize_match_bucket(match_group)[0] == "pvp"


def is_ranked(match_group: str | None) -> bool:
    return normalize_match_bucket(match_group)[0] == "rank_solo"
