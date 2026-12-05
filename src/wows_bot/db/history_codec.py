"""Lossless storage for history payloads. SQL metadata stays queryable as before."""

from __future__ import annotations

import hashlib
import json
import zlib
from typing import Any

# These replay facts are independent of viewer, profile visibility, and rating model.
# Keep identity, derived ratings, and private earnings in the per-owner report.
PUBLIC_REPLAY_FIELDS = (
    "actual_battles_delta", "actual_damage", "actual_frags", "actual_xp",
    "actual_spotting", "actual_potential", "actual_planes", "actual_survived",
    "actual_win", "actual_base_xp", "actual_raw_xp", "actual_damage_received",
    "actual_life_time_sec", "actual_max_health", "actual_damage_breakdown",
    "actual_shots_main", "actual_hits_main", "actual_shots_torpedo",
    "actual_hits_torpedo", "actual_capture_points", "actual_dropped_capture_points",
    "actual_ribbons",
)


def encode_history(value: Any, *, compact: bool) -> str | bytes:
    serialized = json.dumps(value, separators=(",", ":"))
    if compact:
        raw = serialized.encode()
        encoded = zlib.compress(raw)
        if len(encoded) + 2 < len(raw):
            # The prefix leaves room for new codecs and distinguishes stored JSON bytes.
            return b"Z1" + encoded
    return serialized


def decode_history(value: str | bytes) -> Any:
    if isinstance(value, bytes) and value.startswith(b"Z1"):
        try:
            value = zlib.decompress(value[2:])
        except zlib.error as exc:
            raise ValueError("Invalid compressed history payload") from exc
    return json.loads(value)


def split_radar_players(
    players: list[dict[str, Any]], realm: str, arena_id: int
) -> tuple[str, list[dict[str, Any]], list[list[Any]]] | None:
    """Separate an immutable view of the public facts from the owner-specific data."""
    public_by_position = [
        {field: player[field] for field in PUBLIC_REPLAY_FIELDS if field in player}
        if player.get("post_source") == "replay" else {}
        for player in players
    ]
    # Canonical order independent of roster order. Identical facts may share a slot.
    canonical_facts = [
        json.dumps(facts, sort_keys=True, separators=(",", ":")) if facts else ""
        for facts in public_by_position
    ]
    entries = sorted(set(canonical_facts) - {""})
    if not entries:
        return None
    key = hashlib.sha256(json.dumps([realm, arena_id, entries], separators=(",", ":")).encode()).hexdigest()
    index_by_facts = {facts: idx for idx, facts in enumerate(entries)}
    shared = [json.loads(facts) for facts in entries]
    local = [
        [
            index_by_facts.get(canonical, -1),
            {field: value for field, value in player.items() if field not in public},
        ]
        for player, public, canonical in zip(players, public_by_position, canonical_facts, strict=True)
    ]
    return key, shared, local
