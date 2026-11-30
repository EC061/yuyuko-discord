"""Exact per-battle results recovered from a `.wowsreplay` battle-results packet.

The desktop app extracts the server's end-of-battle results JSON from the replay
(packet stream, decrypted + decompressed client-side) and uploads it with the game
build number. The per-player rows are positional arrays with no field names, so we
resolve them with the field lists published per game build by the open-source
`padtrack/wows-constants` project (cached on disk, with a bundled fallback), then
sanity-check the mapping before trusting a single number:

* every player's damage-by-type must add up to their total damage, and
* the uploader must be in the roster.

If the check fails (e.g. a patch reshuffled the layout and no matching field list is
published yet), the upload is rejected and the WG API post-game diff stays in charge.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import time
from pathlib import Path
from typing import Any

import httpx
from loguru import logger

CONSTANTS_BASE_URL = "https://raw.githubusercontent.com/padtrack/wows-constants/main"
BUNDLED_DIR = Path(__file__).resolve().parents[1] / "resources" / "wows_constants"
KEEP_KEYS = (
    "VERSION",
    "CLIENT_PUBLIC_RESULTS_INDICES",
    "COMMON_RESULTS",
    "PLAYER_PRIVATE_RESULTS_INDICES",
    "INIT_ECONOMICS_INDICES",
    "SUBTOTAL_ECONOMICS_INDICES",
    "COMMON_ECONOMICS_INDICES",
)
REQUIRED_PUBLIC_FIELDS = (
    "account_db_id",
    "name",
    "vehicle_type_id",
    "team_id",
    "damage",
    "ships_killed",
    "exp",
    "scouting_damage",
    "agro_art",
    "agro_tpd",
    "is_alive",
    "life_time_sec",
)
NEGATIVE_CACHE_SECONDS = 600
MAX_MISMATCH_RATIO = 0.2

# Sub-variants rolled up into an aggregate field (e.g. damage_bomb = _avia + _alt + _airsupport).
_VARIANT_SUFFIXES = ("_avia", "_alt", "_airsupport")
# Damage to planes / shields is not ship damage and is not part of `damage`.
_NON_SHIP_DAMAGE_PREFIXES = (
    "damage_fighters",
    "damage_bombers",
    "damage_tbombers",
    "damage_skipbombers",
    "damage_abilityplanes",
    "damage_airdefense",
    "damage_planes_by_plane",
    "damage_shields",
)
DAMAGE_CATEGORIES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("ap", ("damage_main_ap",)),
    ("sap", ("damage_main_cs",)),
    ("he", ("damage_main_he",)),
    ("secondary", ("damage_atba_",)),
    ("torpedo", ("damage_tpd_",)),
    ("fire", ("damage_fire",)),
    ("flood", ("damage_flood",)),
    ("ram", ("damage_ram",)),
    ("depth_charge", ("damage_dbomb_direct", "damage_dbomb_splash")),
    (
        "aircraft",
        ("damage_bomb", "damage_tbomb", "damage_rocket", "damage_skip", "damage_dbomb_airsupport", "damage_adbomb"),
    ),
)


class ReplayResultsError(ValueError):
    """Upload can't be trusted (bad shape, unknown layout, failed sanity checks)."""


def roster_key(realm: str, roster: list[tuple[str, int]]) -> str:
    """Stable cross-owner key for one battle: realm + sorted (lower(name), ship_id)."""
    sig = "|".join(sorted(f"{name.strip().lower()}:{int(sid)}" for name, sid in roster))
    return hashlib.sha256(f"{realm}:{sig}".encode()).hexdigest()[:32]


def parse_build(client_version: str | None) -> int | None:
    """'15,10,0,13533378' / '15.10.0.13533378' -> 13533378."""
    if not client_version:
        return None
    parts = [p for p in client_version.replace(".", ",").split(",") if p.strip()]
    try:
        return int(parts[-1]) if parts else None
    except ValueError:
        return None


class ReplayConstantsStore:
    """Field-name lists per game build: memory -> disk cache -> wows-constants -> bundled."""

    def __init__(self, cache_dir: Path, *, base_url: str = CONSTANTS_BASE_URL) -> None:
        self.cache_dir = cache_dir
        self.base_url = base_url.rstrip("/")
        self._mem: dict[int, dict[str, Any]] = {}
        self._failed_at: dict[str, float] = {}
        self._lock = asyncio.Lock()

    @staticmethod
    def _trim(data: dict[str, Any]) -> dict[str, Any]:
        return {k: data[k] for k in KEEP_KEYS if k in data}

    @staticmethod
    def _bundled_builds() -> list[int]:
        return sorted(int(p.stem) for p in BUNDLED_DIR.glob("*.json") if p.stem.isdigit())

    def _load_file(self, path: Path) -> dict[str, Any] | None:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return data if isinstance(data.get("CLIENT_PUBLIC_RESULTS_INDICES"), dict) else None

    async def _fetch_json(self, client: httpx.AsyncClient, path: str) -> Any | None:
        failed = self._failed_at.get(path)
        if failed and time.time() - failed < NEGATIVE_CACHE_SECONDS:
            return None
        try:
            resp = await client.get(f"{self.base_url}/{path}")
            if resp.status_code == 200:
                return resp.json()
            logger.info("wows-constants {} -> HTTP {}", path, resp.status_code)
        except (httpx.HTTPError, ValueError) as exc:
            logger.warning("wows-constants fetch {} failed: {}", path, exc)
        self._failed_at[path] = time.time()
        return None

    async def _fetch_build(self, build: int) -> tuple[dict[str, Any], int] | None:
        async with httpx.AsyncClient(timeout=15.0, follow_redirects=True) as client:
            data = await self._fetch_json(client, f"data/versions/{build}.json")
            if isinstance(data, dict):
                return self._trim(data), build
            manifest = await self._fetch_json(client, "manifest.json")
            if not isinstance(manifest, dict):
                return None
            older = sorted((int(b) for b in manifest if str(b).isdigit() and int(b) <= build), reverse=True)
            for cand in older[:1]:
                cached = self._mem.get(cand) or self._load_file(self.cache_dir / f"{cand}.json")
                if cached is not None:
                    return cached, cand
                data = await self._fetch_json(client, f"data/versions/{cand}.json")
                if isinstance(data, dict):
                    return self._trim(data), cand
        return None

    async def get(self, build: int) -> tuple[dict[str, Any], int]:
        if build in self._mem:
            return self._mem[build], build
        async with self._lock:
            if build in self._mem:
                return self._mem[build], build
            disk = self._load_file(self.cache_dir / f"{build}.json")
            if disk is not None:
                self._mem[build] = disk
                return disk, build
            bundled = self._load_file(BUNDLED_DIR / f"{build}.json")
            if bundled is not None:
                self._mem[build] = bundled
                return bundled, build
            fetched = await self._fetch_build(build)
            if fetched is not None:
                data, used = fetched
                try:
                    self.cache_dir.mkdir(parents=True, exist_ok=True)
                    (self.cache_dir / f"{used}.json").write_text(
                        json.dumps(data, separators=(",", ":")), encoding="utf-8"
                    )
                except OSError as exc:
                    logger.warning("Could not cache wows-constants build {}: {}", used, exc)
                self._mem[used] = data
                if used == build:
                    return data, used
                return data, used
            # Offline / not published yet: newest bundled list not newer than the build, else newest.
            builds = self._bundled_builds()
            if not builds:
                raise ReplayResultsError("no_constants_available")
            pick = max([b for b in builds if b <= build] or builds)
            data = self._load_file(BUNDLED_DIR / f"{pick}.json")
            if data is None:
                raise ReplayResultsError("no_constants_available")
            return data, pick


def _num(v: Any) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return 0.0
    return float(v)


def _counted_damage_keys(indices: dict[str, int]) -> list[str]:
    keys: list[str] = []
    for k in indices:
        if not k.startswith("damage_") or k.startswith(_NON_SHIP_DAMAGE_PREFIXES):
            continue
        variant = next((s for s in _VARIANT_SUFFIXES if k.endswith(s)), None)
        if variant and k[: -len(variant)] in indices:
            continue  # already included in the aggregate field
        keys.append(k)
    return keys


def _category(key: str) -> str:
    for cat, prefixes in DAMAGE_CATEGORIES:
        if key.startswith(prefixes):
            return cat
    return "other"


def _received_damage_keys(indices: dict[str, int]) -> list[str]:
    keys: list[str] = []
    for k in indices:
        if not k.startswith("received_damage_") or "from_buildings" in k or k == "received_damage_shield":
            continue
        variant = next((s for s in _VARIANT_SUFFIXES if k.endswith(s)), None)
        if variant and k[: -len(variant)] in indices:
            continue
        keys.append(k)
    return keys


def normalize_results(raw: dict[str, Any], constants: dict[str, Any]) -> dict[str, Any]:
    """Resolve positional rows to named per-player stats and validate the mapping."""
    indices: dict[str, int] = constants.get("CLIENT_PUBLIC_RESULTS_INDICES") or {}
    missing = [f for f in REQUIRED_PUBLIC_FIELDS if f not in indices]
    if missing:
        raise ReplayResultsError(f"constants_missing_fields:{','.join(missing)}")
    ppi = raw.get("playersPublicInfo")
    if not isinstance(ppi, dict) or not ppi:
        raise ReplayResultsError("no_players")
    common_names: list[str] = constants.get("COMMON_RESULTS") or []
    common_list = raw.get("commonList") or []
    common = {name: common_list[i] for i, name in enumerate(common_names) if i < len(common_list)}

    max_index = max(indices.values())
    dmg_keys = _counted_damage_keys(indices)
    recv_keys = _received_damage_keys(indices)
    ribbon_keys = [k for k in indices if k.startswith("RIBBON_")]
    plane_keys = [k for k in indices if k.startswith("planes_killed_") and not k.startswith("planes_killed_by_")]

    players: list[dict[str, Any]] = []
    mismatched = 0
    for row in ppi.values():
        if not isinstance(row, list) or len(row) <= max_index:
            raise ReplayResultsError("row_layout_mismatch")

        def g(name: str, row: list[Any] = row) -> Any:
            return row[indices[name]]

        name = g("name")
        if not isinstance(name, str) or not name:
            raise ReplayResultsError("row_layout_mismatch")
        breakdown: dict[str, int] = {}
        for k in dmg_keys:
            v = _num(g(k))
            if v:
                cat = _category(k)
                breakdown[cat] = breakdown.get(cat, 0) + int(round(v))
        total = int(round(_num(g("damage"))))
        if abs(sum(breakdown.values()) - total) > 1:
            mismatched += 1

        def pair(prefix: str, groups: tuple[str, ...], row: list[Any] = row) -> int:
            return int(sum(_num(row[indices[f"{prefix}{s}"]]) for s in groups if f"{prefix}{s}" in indices))

        mb = ("main_ap", "main_cs", "main_he")
        ribbons = {
            k.removeprefix("RIBBON_").lower(): int(_num(g(k))) for k in ribbon_keys if _num(g(k)) > 0
        }
        players.append(
            {
                "account_db_id": int(_num(g("account_db_id"))),
                "name": name,
                "clan_tag": str(g("clan_tag") or "") if "clan_tag" in indices else "",
                "ship_id": int(_num(g("vehicle_type_id"))),
                "team_id": int(_num(g("team_id"))),
                "is_hidden": bool(g("is_hidden")) if "is_hidden" in indices else False,
                "damage": total,
                "frags": int(_num(g("ships_killed"))),
                "xp": int(_num(g("exp"))),
                "raw_xp": int(_num(g("raw_exp"))) if "raw_exp" in indices else None,
                "spotting": int(round(_num(g("scouting_damage")))),
                "potential": int(round(_num(g("agro_art")) + _num(g("agro_tpd")))),
                "planes": int(sum(_num(g(k)) for k in plane_keys)),
                "survived": bool(g("is_alive")),
                "life_time_sec": int(round(_num(g("life_time_sec")))),
                "damage_received": int(round(sum(_num(g(k)) for k in recv_keys))),
                "max_health": int(_num(g("max_health"))) if "max_health" in indices else None,
                "capture_points": int(_num(g("capture_points"))) if "capture_points" in indices else 0,
                "damage_breakdown": breakdown,
                "shots_main": pair("shots_", mb),
                "hits_main": pair("hits_", mb),
                "shots_torpedo": int(_num(g("shots_tpd"))) if "shots_tpd" in indices else 0,
                "hits_torpedo": int(_num(g("hits_tpd"))) if "hits_tpd" in indices else 0,
                "ribbons": ribbons,
            }
        )

    if mismatched > max(1, int(len(players) * MAX_MISMATCH_RATIO)):
        raise ReplayResultsError(f"damage_check_failed:{mismatched}/{len(players)}")

    uploader = int(_num(raw.get("accountDBID")))
    if uploader <= 0 or not any(p["account_db_id"] == uploader for p in players):
        raise ReplayResultsError("uploader_not_in_roster")

    return {
        "arena_unique_id": int(_num(raw.get("arenaUniqueID") or common.get("arena_id"))),
        "duration_sec": int(_num(common.get("duration_sec"))),
        "winner_team_id": int(_num(common.get("winner_team_id"))) if "winner_team_id" in common else None,
        "uploader_account_db_id": uploader,
        "players": players,
        "private": {str(uploader): _private_earnings(raw, constants)},
        "damage_mismatches": mismatched,
    }


def _private_earnings(raw: dict[str, Any], constants: dict[str, Any]) -> dict[str, Any]:
    """Uploader-only earnings (base credits / XP before service costs & boosters)."""
    out: dict[str, Any] = {"credits": None, "xp": None}
    pdl = raw.get("privateDataList")
    pidx = constants.get("PLAYER_PRIVATE_RESULTS_INDICES") or {}
    iidx = constants.get("INIT_ECONOMICS_INDICES") or {}
    if not isinstance(pdl, list) or "init_economics" not in pidx:
        return out
    i = pidx["init_economics"]
    init = pdl[i] if i < len(pdl) else None
    if not isinstance(init, list):
        return out
    if "credits" in iidx and iidx["credits"] < len(init):
        out["credits"] = int(_num(init[iidx["credits"]]))
    if "exp" in iidx and iidx["exp"] < len(init):
        out["xp"] = int(_num(init[iidx["exp"]]))
    return out


def merge_results(existing: dict[str, Any] | None, incoming: dict[str, Any]) -> dict[str, Any]:
    """Squadmates upload the same battle: keep the public rows, union everyone's private earnings."""
    if existing is None:
        return incoming
    merged = dict(existing)
    merged["private"] = {**(existing.get("private") or {}), **(incoming.get("private") or {})}
    return merged
