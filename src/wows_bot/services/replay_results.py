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
import math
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
MAX_FAILED_CACHE_ENTRIES = 256
MAX_CONSTANTS_BYTES = 2 * 1024 * 1024
MAX_CONSTANTS_INDEX = 4096
MIN_BUILD_NUMBER = 1_000_000
MAX_BUILD_NUMBER = 99_999_999
MAX_MISMATCH_RATIO = 0.2

# Plausible per-player / per-battle bounds to reject forged or corrupted replay payloads.
MAX_SQLITE_INT = (1 << 63) - 1
MIN_ACCOUNT_DB_ID = -(1 << 62)
MAX_PLAYERS = 64
MAX_TEAM_ID = 16
MAX_PLAYER_DAMAGE = 2_000_000
MAX_PLAYER_FRAGS = 32
MAX_PLAYER_XP = 50_000
MAX_PLAYER_POTENTIAL = 20_000_000
MAX_PLAYER_PLANES = 500
MAX_PLAYER_HEALTH = 500_000
MAX_CAPTURE_POINTS = 10_000
MAX_PLAYER_SHOTS = 20_000
MAX_RIBBON_VALUE = 10_000
MAX_RIBBONS_TOTAL = 20_000
MAX_BATTLE_DURATION_SEC = 7_200
MAX_PRIVATE_CREDITS = 50_000_000
MAX_PRIVATE_XP = 500_000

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


class ReplayConflictError(Exception):
    """Replay conflicts with already-accepted authoritative battle data (maps to HTTP 409)."""


def roster_key(realm: str, roster: list[tuple[str, int]]) -> str:
    """Stable cross-owner key for one battle: realm + sorted (lower(name), ship_id)."""
    sig = "|".join(sorted(f"{name.strip().lower()}:{int(sid)}" for name, sid in roster))
    return hashlib.sha256(f"{realm}:{sig}".encode()).hexdigest()[:32]


def parse_build(client_version: str | None) -> int | None:
    """'15,10,0,13533378' / '15.10.0.13533378' -> 13533378."""
    if not client_version:
        return None
    parts = [p.strip() for p in client_version.replace(".", ",").split(",") if p.strip()]
    if not parts or not (parts[-1].isascii() and parts[-1].isdigit()):
        return None
    build = int(parts[-1])
    if not (MIN_BUILD_NUMBER <= build <= MAX_BUILD_NUMBER):
        return None
    return build


def _is_valid_constants(data: Any) -> bool:
    """Validate untrusted wows-constants JSON before using or caching it."""
    if not isinstance(data, dict):
        return False
    pub = data.get("CLIENT_PUBLIC_RESULTS_INDICES")
    if not isinstance(pub, dict) or not pub:
        return False
    for key, val in data.items():
        if not isinstance(key, str):
            return False
        if key.endswith("_INDICES"):
            if not isinstance(val, dict):
                return False
            for k, v in val.items():
                if not isinstance(k, str):
                    return False
                if isinstance(v, bool) or not isinstance(v, int) or not (0 <= v < MAX_CONSTANTS_INDEX):
                    return False
    if "COMMON_RESULTS" in data:
        common = data["COMMON_RESULTS"]
        if not isinstance(common, list) or not all(isinstance(x, str) for x in common):
            return False
    return True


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

    def _record_failure(self, path: str) -> None:
        now = time.time()
        self._failed_at.pop(path, None)
        self._failed_at[path] = now
        while len(self._failed_at) > MAX_FAILED_CACHE_ENTRIES:
            oldest = min(self._failed_at, key=self._failed_at.__getitem__)
            self._failed_at.pop(oldest, None)

    def _load_file(self, path: Path) -> dict[str, Any] | None:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return data if _is_valid_constants(data) else None

    async def _fetch_json(self, client: httpx.AsyncClient, path: str) -> Any | None:
        failed = self._failed_at.get(path)
        if failed and time.time() - failed < NEGATIVE_CACHE_SECONDS:
            return None
        try:
            async with client.stream("GET", f"{self.base_url}/{path}") as resp:
                if resp.status_code != 200:
                    logger.info("wows-constants {} -> HTTP {}", path, resp.status_code)
                    self._record_failure(path)
                    return None
                cl = resp.headers.get("content-length")
                if cl is not None:
                    try:
                        if int(cl) > MAX_CONSTANTS_BYTES:
                            logger.warning(
                                "wows-constants {} rejected: content-length {} > {}",
                                path,
                                cl,
                                MAX_CONSTANTS_BYTES,
                            )
                            self._record_failure(path)
                            return None
                    except ValueError:
                        pass
                buf = bytearray()
                async for chunk in resp.aiter_bytes():
                    buf.extend(chunk)
                    if len(buf) > MAX_CONSTANTS_BYTES:
                        logger.warning(
                            "wows-constants {} rejected: body exceeded {} bytes",
                            path,
                            MAX_CONSTANTS_BYTES,
                        )
                        self._record_failure(path)
                        return None
                return json.loads(buf.decode("utf-8"))
        except (httpx.HTTPError, ValueError, UnicodeDecodeError) as exc:
            logger.warning("wows-constants fetch {} failed: {}", path, exc)
        self._record_failure(path)
        return None

    async def _fetch_build(self, build: int) -> tuple[dict[str, Any], int] | None:
        async with httpx.AsyncClient(timeout=15.0, follow_redirects=False) as client:
            build_path = f"data/versions/{build}.json"
            data = await self._fetch_json(client, build_path)
            if data is not None:
                if _is_valid_constants(data):
                    return self._trim(data), build
                logger.warning("wows-constants {} rejected: invalid schema", build_path)
                self._record_failure(build_path)
            manifest = await self._fetch_json(client, "manifest.json")
            if not isinstance(manifest, dict):
                return None
            older = sorted(
                (
                    int(b)
                    for b in manifest
                    if str(b).isascii()
                    and str(b).isdigit()
                    and MIN_BUILD_NUMBER <= int(b) <= build
                    and int(b) <= MAX_BUILD_NUMBER
                ),
                reverse=True,
            )
            for cand in older[:1]:
                cached = self._mem.get(cand) or self._load_file(self.cache_dir / f"{cand}.json")
                if cached is not None:
                    return cached, cand
                cand_path = f"data/versions/{cand}.json"
                data = await self._fetch_json(client, cand_path)
                if data is not None:
                    if _is_valid_constants(data):
                        return self._trim(data), cand
                    logger.warning("wows-constants {} rejected: invalid schema", cand_path)
                    self._record_failure(cand_path)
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
                if _is_valid_constants(data):
                    try:
                        self.cache_dir.mkdir(parents=True, exist_ok=True)
                        (self.cache_dir / f"{used}.json").write_text(
                            json.dumps(data, separators=(",", ":")), encoding="utf-8"
                        )
                    except OSError as exc:
                        logger.warning("Could not cache wows-constants build {}: {}", used, exc)
                    self._mem[used] = data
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


def _finite_num(v: Any, *, field: str, allow_negative: bool = False) -> float:
    if v is None:
        return 0.0
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise ReplayResultsError(f"invalid_number:{field}")
    try:
        f = float(v)
    except OverflowError as exc:
        raise ReplayResultsError(f"non_finite_number:{field}") from exc
    if not math.isfinite(f):
        raise ReplayResultsError(f"non_finite_number:{field}")
    if not allow_negative and f < 0:
        raise ReplayResultsError(f"negative_value:{field}")
    return f


def _bounded_int(
    v: Any, *, field: str, max_val: int, min_val: int = 0
) -> int:
    if v is None:
        val = 0
    elif isinstance(v, bool) or not isinstance(v, (int, float)):
        raise ReplayResultsError(f"invalid_number:{field}")
    elif isinstance(v, int):
        val = v
    else:
        if not math.isfinite(v):
            raise ReplayResultsError(f"non_finite_number:{field}")
        val = int(round(v))
    if val < min_val or val > max_val:
        raise ReplayResultsError(f"value_out_of_bounds:{field}")
    return val


def _bounded_sum(
    values: list[Any], *, field: str, max_val: int
) -> int:
    total = 0.0
    for v in values:
        total += _finite_num(v, field=field)
    if not math.isfinite(total):
        raise ReplayResultsError(f"non_finite_number:{field}")
    out = int(round(total))
    if out < 0 or out > max_val:
        raise ReplayResultsError(f"value_out_of_bounds:{field}")
    return out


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
    if not isinstance(raw, dict):
        raise ReplayResultsError("invalid_payload")
    indices: dict[str, int] = constants.get("CLIENT_PUBLIC_RESULTS_INDICES") or {}
    missing = [f for f in REQUIRED_PUBLIC_FIELDS if f not in indices]
    if missing:
        raise ReplayResultsError(f"constants_missing_fields:{','.join(missing)}")
    ppi = raw.get("playersPublicInfo")
    if not isinstance(ppi, dict) or not (1 <= len(ppi) <= MAX_PLAYERS):
        raise ReplayResultsError("no_players")
    common_names: list[str] = constants.get("COMMON_RESULTS") or []
    raw_common = raw.get("commonList")
    if raw_common is None:
        common_list: list[Any] = []
    elif isinstance(raw_common, list):
        common_list = raw_common
    else:
        raise ReplayResultsError("invalid_common_list")
    raw_private = raw.get("privateDataList")
    if raw_private is not None and not isinstance(raw_private, list):
        raise ReplayResultsError("invalid_private_data_list")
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
        clan_tag_val = g("clan_tag") if "clan_tag" in indices else ""
        if clan_tag_val is not None and not isinstance(clan_tag_val, str):
            raise ReplayResultsError("row_layout_mismatch")

        breakdown: dict[str, int] = {}
        for k in dmg_keys:
            v = _finite_num(g(k), field=k)
            if v > MAX_PLAYER_DAMAGE:
                raise ReplayResultsError(f"value_out_of_bounds:{k}")
            if v:
                cat = _category(k)
                breakdown[cat] = breakdown.get(cat, 0) + int(round(v))
        total = _bounded_int(g("damage"), field="damage", max_val=MAX_PLAYER_DAMAGE)
        if abs(sum(breakdown.values()) - total) > 1:
            mismatched += 1

        def pair(prefix: str, groups: tuple[str, ...], row: list[Any] = row) -> int:
            vals = [row[indices[f"{prefix}{s}"]] for s in groups if f"{prefix}{s}" in indices]
            return _bounded_sum(vals, field=f"{prefix}main", max_val=MAX_PLAYER_SHOTS)

        mb = ("main_ap", "main_cs", "main_he")
        ribbons: dict[str, int] = {}
        ribbon_total = 0
        for k in ribbon_keys:
            rv = _bounded_int(g(k), field=k, max_val=MAX_RIBBON_VALUE)
            if rv > 0:
                ribbons[k.removeprefix("RIBBON_").lower()] = rv
                ribbon_total += rv
        if ribbon_total > MAX_RIBBONS_TOTAL:
            raise ReplayResultsError("value_out_of_bounds:ribbons")

        players.append(
            {
                "account_db_id": _bounded_int(
                    g("account_db_id"),
                    field="account_db_id",
                    min_val=MIN_ACCOUNT_DB_ID,
                    max_val=MAX_SQLITE_INT,
                ),
                "name": name,
                "clan_tag": str(clan_tag_val or ""),
                "ship_id": _bounded_int(g("vehicle_type_id"), field="vehicle_type_id", max_val=MAX_SQLITE_INT),
                "team_id": _bounded_int(g("team_id"), field="team_id", max_val=MAX_TEAM_ID),
                "is_hidden": bool(g("is_hidden")) if "is_hidden" in indices else False,
                "damage": total,
                "frags": _bounded_int(g("ships_killed"), field="ships_killed", max_val=MAX_PLAYER_FRAGS),
                "xp": _bounded_int(g("exp"), field="exp", max_val=MAX_PLAYER_XP),
                "raw_xp": _bounded_int(g("raw_exp"), field="raw_exp", max_val=MAX_PLAYER_XP)
                if "raw_exp" in indices
                else None,
                "spotting": _bounded_int(g("scouting_damage"), field="scouting_damage", max_val=MAX_PLAYER_DAMAGE),
                "potential": _bounded_sum(
                    [g("agro_art"), g("agro_tpd")], field="potential", max_val=MAX_PLAYER_POTENTIAL
                ),
                "planes": _bounded_sum([g(k) for k in plane_keys], field="planes", max_val=MAX_PLAYER_PLANES),
                "survived": bool(g("is_alive")),
                "life_time_sec": _bounded_int(
                    g("life_time_sec"), field="life_time_sec", max_val=MAX_BATTLE_DURATION_SEC
                ),
                "damage_received": _bounded_sum(
                    [g(k) for k in recv_keys], field="damage_received", max_val=MAX_PLAYER_DAMAGE
                ),
                "max_health": _bounded_int(g("max_health"), field="max_health", max_val=MAX_PLAYER_HEALTH)
                if "max_health" in indices
                else None,
                "capture_points": _bounded_int(
                    g("capture_points"), field="capture_points", max_val=MAX_CAPTURE_POINTS
                )
                if "capture_points" in indices
                else 0,
                "damage_breakdown": breakdown,
                "shots_main": pair("shots_", mb),
                "hits_main": pair("hits_", mb),
                "shots_torpedo": _bounded_int(g("shots_tpd"), field="shots_tpd", max_val=MAX_PLAYER_SHOTS)
                if "shots_tpd" in indices
                else 0,
                "hits_torpedo": _bounded_int(g("hits_tpd"), field="hits_tpd", max_val=MAX_PLAYER_SHOTS)
                if "hits_tpd" in indices
                else 0,
                "ribbons": ribbons,
            }
        )

    if mismatched > max(1, int(len(players) * MAX_MISMATCH_RATIO)):
        raise ReplayResultsError(f"damage_check_failed:{mismatched}/{len(players)}")

    uploader = _bounded_int(raw.get("accountDBID"), field="accountDBID", max_val=MAX_SQLITE_INT)
    if uploader <= 0 or not any(p["account_db_id"] == uploader for p in players):
        raise ReplayResultsError("uploader_not_in_roster")

    raw_arena_id = raw.get("arenaUniqueID")
    if raw_arena_id is None:
        raw_arena_id = common.get("arena_id")
    arena_unique_id = _bounded_int(raw_arena_id, field="arena_unique_id", max_val=MAX_SQLITE_INT)
    duration_sec = _bounded_int(
        common.get("duration_sec"), field="duration_sec", max_val=MAX_BATTLE_DURATION_SEC
    )
    winner_raw = common.get("winner_team_id")
    winner_team_id = (
        _bounded_int(winner_raw, field="winner_team_id", min_val=-1, max_val=MAX_TEAM_ID)
        if "winner_team_id" in common and winner_raw is not None
        else None
    )
    start_dt_raw = common.get("start_dt")
    start_dt: int | None = None
    if isinstance(start_dt_raw, int) and not isinstance(start_dt_raw, bool) and 0 < start_dt_raw <= MAX_SQLITE_INT:
        start_dt = start_dt_raw

    return {
        "arena_unique_id": arena_unique_id,
        "start_dt": start_dt,
        "duration_sec": duration_sec,
        "winner_team_id": winner_team_id,
        "uploader_account_db_id": uploader,
        "players": players,
        "private": {str(uploader): _private_earnings(raw, constants)},
        "damage_mismatches": mismatched,
    }


def canonical_public_fingerprint(normalized: dict[str, Any]) -> str:
    """Deterministic hash of normalized public battle results (ignores uploader identity & private earnings)."""
    sorted_players = sorted(
        normalized.get("players") or [],
        key=lambda p: (int(p.get("account_db_id") or 0), str(p.get("name") or "").lower(), int(p.get("ship_id") or 0)),
    )
    canonical = {
        "arena_unique_id": int(normalized.get("arena_unique_id") or 0),
        "duration_sec": int(normalized.get("duration_sec") or 0),
        "winner_team_id": normalized.get("winner_team_id"),
        "players": sorted_players,
    }
    blob = json.dumps(canonical, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()[:32]


def _private_earnings(raw: dict[str, Any], constants: dict[str, Any]) -> dict[str, Any]:
    """Uploader-only earnings (base credits / XP before service costs & boosters)."""
    out: dict[str, Any] = {"credits": None, "xp": None}
    pdl = raw.get("privateDataList")
    pidx = constants.get("PLAYER_PRIVATE_RESULTS_INDICES") or {}
    iidx = constants.get("INIT_ECONOMICS_INDICES") or {}
    if pdl is None or "init_economics" not in pidx:
        return out
    if not isinstance(pdl, list):
        raise ReplayResultsError("invalid_private_data_list")
    i = pidx["init_economics"]
    init = pdl[i] if i < len(pdl) else None
    if init is None:
        return out
    if not isinstance(init, list):
        raise ReplayResultsError("invalid_private_economics")
    if "credits" in iidx and iidx["credits"] < len(init) and init[iidx["credits"]] is not None:
        out["credits"] = _bounded_int(
            init[iidx["credits"]], field="private_credits", max_val=MAX_PRIVATE_CREDITS
        )
    if "exp" in iidx and iidx["exp"] < len(init) and init[iidx["exp"]] is not None:
        out["xp"] = _bounded_int(init[iidx["exp"]], field="private_xp", max_val=MAX_PRIVATE_XP)
    return out


def merge_results(existing: dict[str, Any] | None, incoming: dict[str, Any]) -> dict[str, Any]:
    """Squadmates upload the same battle: keep the public rows, union everyone's private earnings.

    Raises ReplayConflictError if a second upload for the same (roster_key, arena_unique_id)
    carries conflicting public battle statistics.
    """
    inc_id = int(incoming["uploader_account_db_id"])
    if existing is None:
        out = dict(incoming)
        out["uploader_account_db_ids"] = [inc_id]
        return out
    if canonical_public_fingerprint(existing) != canonical_public_fingerprint(incoming):
        raise ReplayConflictError("replay_public_results_conflict")
    merged = dict(existing)
    merged_private: dict[str, dict[str, Any]] = {
        k: dict(v) for k, v in (existing.get("private") or {}).items() if isinstance(v, dict)
    }
    for k, inc_earn in (incoming.get("private") or {}).items():
        if not isinstance(inc_earn, dict):
            continue
        cur_earn = merged_private.get(k)
        if cur_earn is None:
            merged_private[k] = dict(inc_earn)
        else:
            # Never erase an already-known credits/xp value with None from a sparse upload.
            merged_private[k] = {
                "credits": inc_earn.get("credits") if inc_earn.get("credits") is not None else cur_earn.get("credits"),
                "xp": inc_earn.get("xp") if inc_earn.get("xp") is not None else cur_earn.get("xp"),
            }
    merged["private"] = merged_private
    prev_ids = existing.get("uploader_account_db_ids")
    if isinstance(prev_ids, list) and prev_ids:
        ids = {int(x) for x in prev_ids}
    elif existing.get("uploader_account_db_id") is not None:
        ids = {int(existing["uploader_account_db_id"])}
    else:
        ids = set()
    ids.add(inc_id)
    merged["uploader_account_db_ids"] = sorted(ids)
    return merged
