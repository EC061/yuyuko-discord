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
import copy
import hashlib
import json
import math
import re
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
    "CLIENT_VEH_INTERACTION_DETAILS",
    "DEATH_REASONS",
    "FINISH_REASONS",
    "CONSUMABLE_IDS",
)
CONSTANTS_CACHE_SUBDIR = "v2"
_SAFE_CONSTANTS_IDENT_RE = re.compile(r"^[A-Za-z0-9_]{1,64}$")

# `playersPublicInfo[...][killer_weapon]` uses WoWS's `DamageStatWeapon` (`enum_weapon`) IDs, NOT
# `DEATH_REASONS` (which is the in-battle kill-feed packet enum where e.g. 2=ATBA and 17=AP_SHELL,
# whereas in `DamageStatWeapon` 1=MAIN_AP, 2=MAIN_HE, 4=ATBA_HE, 7=TORPEDO, 11=BOMBER_HE, 17=BURN,
# 32=MAIN_CS/SAP, 59=TORPEDO_DEEP). Mapped to canonical weapon names consumed by postgame_analyzer.
KILLER_WEAPON_ID_MAP: dict[int, str] = {
    1: "AP_SHELL",               # MAIN_AP
    2: "HE_SHELL",               # MAIN_HE
    3: "ATBA_AP",                # ATBA_AP
    4: "ATBA_HE",                # ATBA_HE
    5: "AP_SHELL",               # MAIN_AI_AP
    6: "HE_SHELL",               # MAIN_AI_HE
    7: "TORPEDO",                # TORPEDO
    10: "BOMB_AP",               # BOMBER_AP
    11: "BOMB_HE",               # BOMBER_HE
    12: "TBOMB",                 # TBOMBER
    17: "BURNING",               # BURN
    18: "RAM",                   # RAM
    19: "TERRAIN",               # TERRAIN
    20: "FLOOD",                 # FLOOD
    21: "MIRROR",                # MIRROR
    25: "SEA_MINE",              # SEA_MINE
    27: "DBOMB",                 # DBOMB (ship depth charge)
    28: "ROCKET_HE",             # ROCKET_HE
    32: "CS_SHELL",              # MAIN_CS (main battery SAP)
    33: "ATBA_CS",               # ATBA_CS (secondary SAP)
    35: "TORPEDO_HOMING",        # TORPEDO_ACC (sub homing torp)
    36: "TORPEDO_HOMING",        # TORPEDO_MAG
    40: "TORPEDO_SUB",           # TORPEDO_ACC_OFF
    41: "ROCKET_AP",             # ROCKET_AP
    42: "SKIP_BOMB_HE",          # SKIP_HE
    43: "SKIP_BOMB_AP",          # SKIP_AP
    45: "SECTOR_WAVE",           # SECTOR_WAVE
    51: "AIRSTRIKE_AP",          # BOMBER_AP_ASUP
    52: "AIRSTRIKE_HE",          # BOMBER_HE_ASUP (Dutch airstrike)
    53: "AIRSTRIKE_TBOMB",       # TBOMBER_ASUP
    54: "AIRSTRIKE_ROCKET_HE",   # ROCKET_HE_ASUP
    55: "AIRSTRIKE_ROCKET_AP",   # ROCKET_AP_ASUP
    56: "AIRSTRIKE_SKIP_HE",     # SKIP_HE_ASUP
    57: "AIRSTRIKE_SKIP_AP",     # SKIP_AP_ASUP
    58: "ADBOMB",                # DBOMB_ASUP (ASW airstrike)
    59: "TORPEDO_DEEP",          # TORPEDO_DEEP
    60: "TORPEDO_SUB",           # TORPEDO_ALTER
    61: "AIRSTRIKE",             # AIR_SUPPORT
    62: "BOMB_AP",               # BOMBER_AP_ALTER
    63: "BOMB_HE",               # BOMBER_HE_ALTER
    64: "TBOMB",                 # TBOMBER_ALTER
    65: "ROCKET_HE",             # ROCKET_HE_ALTER
    66: "ROCKET_AP",             # ROCKET_AP_ALTER
    67: "SKIP_BOMB_HE",          # SKIP_HE_ALTER
    68: "SKIP_BOMB_AP",          # SKIP_AP_ALTER
    69: "DBOMB",                 # DBOMB_ALTER
    71: "BOMB_AP",               # BOMBER_AP_TC
    72: "BOMB_HE",               # BOMBER_HE_TC
    73: "TBOMB",                 # TBOMBER_TC
    74: "ROCKET_HE",             # ROCKET_HE_TC
    75: "ROCKET_AP",             # ROCKET_AP_TC
    76: "SKIP_BOMB_HE",          # SKIP_HE_TC
    77: "SKIP_BOMB_AP",          # SKIP_AP_TC
    78: "DBOMB",                 # DBOMB_TC
    82: "TORPEDO",               # TORPEDO_PHOTON
    83: "MISSILE",               # MISSILE
}
FINISH_REASON_ALLOWLIST: frozenset[str] = frozenset({
    "MAIN_TASK_COMPLETE", "SCORE_EXCESS", "TECHNICAL", "UNKNOWN",
    "MAIN_TASK_FAILED", "TARGET_PULLED_TO_DESTINATION", "EXTERMINATION",
    "FAILURE", "PROTECTED_TARGETS_DESTROYED", "BASE",
    "PROTECTED_TARGETS_SURVIVED", "TIMEOUT", "TARGET_REACHED_DESTINATION",
    "SCORE_ZERO", "SCORE", "SCORE_ON_TIMEOUT",
})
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
MAX_TPDS_SPOTTED = 1_024
MAX_SCENARIO_NAME_LEN = 128
MAX_CONTEXT_ID = (1 << 31) - 1
# Scoreboard XP is rounded from raw XP x win/rank multipliers (>= 1.0); allow rounding slack only.
RAW_XP_TOLERANCE = 2

# Bumped whenever normalize_results() starts extracting new fields or changes a derived value.
# v1: original public rows. v2: cp_* objective points, richer spotting/HP/killer fields,
#     potential includes air/depth-charge aggro, battle_context.
# v3: ASW airstrike damage_adbomb / damage_dbomb_airsupport deduplicated and categorized under
#     depth_charge; received_damage_adbomb / received_damage_dbomb_airsupport deduplicated via alias.
# v4: Fixed falsy team_id == 0 check in _verify_xp_multiplier; xp_verified recomputed cleanly.
# v5: Tier A deep extraction — vehicle_id, potential_breakdown, received_damage_breakdown,
#     received_threat_subtypes (sub homing torp / Dutch & ASW airstrikes / DoT), healed_hp_min,
#     killer_veh_id, killer_weapon, received_module_crits, Tier A kill_feed / team_alive_curve,
#     finish_reason, and perspective-scoped validated interactions_dealt.
# v6: Fixed killer_weapon decoding to use WoWS DamageStatWeapon (`enum_weapon`) instead of
#     DEATH_REASONS (e.g. 2=HE_SHELL not ATBA, 17=BURNING not AP_SHELL, 59=TORPEDO_DEEP), and
#     categorized received_damage_dbomb under depth_charge instead of other.
NORMALIZATION_VERSION = 6

# Public per-player fields first extracted in v2; merge_results() backfills them into v1 rows.
V2_PLAYER_BACKFILL_FIELDS = (
    "raw_xp",
    "dropped_capture_points",
    "cp_capture_points",
    "cp_dropped_points",
    "first_ships_spotted_by_ship",
    "first_ships_spotted_by_plane",
    "tpds_spotted",
    "remained_hp",
    "prebattle_id",
    "killer_db_id",
    "team_damage",
)
V5_PLAYER_BACKFILL_FIELDS = (
    "vehicle_id",
    "potential_breakdown",
    "received_damage_breakdown",
    "received_threat_subtypes",
    "healed_hp_min",
    "killer_veh_id",
    "killer_weapon",
    "received_module_crits",
)
# Explicit v4 allowlist for canonical_public_fingerprint() so v5 enrichment or perspective-scoped
# fields never cause false HTTP 409 conflicts across squadmate uploads.
V4_FINGERPRINT_PLAYER_FIELDS = (
    "account_db_id", "name", "clan_tag", "ship_id", "team_id", "is_hidden",
    "damage", "frags", "xp", "raw_xp", "spotting", "potential", "planes",
    "survived", "life_time_sec", "damage_received", "max_health", "remained_hp",
    "capture_points", "dropped_capture_points", "cp_capture_points", "cp_dropped_points",
    "first_ships_spotted_by_ship", "first_ships_spotted_by_plane", "tpds_spotted",
    "prebattle_id", "killer_db_id", "team_damage", "damage_breakdown",
    "shots_main", "hits_main", "shots_torpedo", "hits_torpedo", "ribbons",
)
# Derived fields whose newer definition supersedes older versions (same raw inputs, corrected rollup).
V2_PLAYER_RECOMPUTED_FIELDS = ("potential",)
V3_PLAYER_RECOMPUTED_FIELDS = ("damage_breakdown", "damage_received")
V6_PLAYER_RECOMPUTED_FIELDS = ("killer_weapon", "received_damage_breakdown")
_COMMON_CONTEXT_INT_FIELDS = (
    "game_mode",
    "team_build_type_id",
    "map_type_id",
    "pve_operation_id",
    "event_operation_id",
    "win_type_id",
)

# Sub-variants rolled up into an aggregate field (e.g. damage_bomb = _avia + _alt + _airsupport).
_VARIANT_SUFFIXES = ("_avia", "_alt", "_airsupport")
# Sub-variants whose aggregate field name does not match stripping `_airsupport`/`_avia`/`_alt`.
# In WoWS, ASW airstrike depth-charge damage is reported identically in BOTH `damage_adbomb` and
# `damage_dbomb_airsupport` (and likewise for `received_damage_*`), while `received_damage_dbomb`
# tracks ship-dropped depth charges (`damage_dbomb_direct`/`_splash`), not airstrikes.
_AGGREGATE_VARIANT_ALIASES: dict[str, str] = {
    "damage_dbomb_airsupport": "damage_adbomb",
    "received_damage_dbomb_airsupport": "received_damage_adbomb",
}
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
    ("depth_charge", ("damage_dbomb", "damage_adbomb")),
    (
        "aircraft",
        ("damage_bomb", "damage_tbomb", "damage_rocket", "damage_skip"),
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
    if "CLIENT_VEH_INTERACTION_DETAILS" in data:
        cvid = data["CLIENT_VEH_INTERACTION_DETAILS"]
        if not isinstance(cvid, list) or not all(
            isinstance(x, str) and bool(_SAFE_CONSTANTS_IDENT_RE.match(x)) for x in cvid
        ):
            return False
    if "DEATH_REASONS" in data and not isinstance(data["DEATH_REASONS"], dict):
        return False
    return not ("FINISH_REASONS" in data and not isinstance(data["FINISH_REASONS"], dict))


class ReplayConstantsStore:
    """Field-name lists per game build: memory -> disk cache -> wows-constants -> bundled."""

    def __init__(self, cache_dir: Path, *, base_url: str = CONSTANTS_BASE_URL) -> None:
        self.cache_dir = cache_dir / CONSTANTS_CACHE_SUBDIR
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


def _parse_remained_hp(v: Any) -> tuple[int, float]:
    """Validate and normalize `remained_hp`, returning `(clamped_hp, raw_numeric)`.

    WoWS replays can report `remained_hp > max_health` (Arms Race / HP buff modifiers / rounding)
    or negative overkill values when sunk. We validate strict finite bounds BEFORE rounding
    (`-MAX_PLAYER_HEALTH <= raw <= MAX_PLAYER_HEALTH`), preserve above-max values, and clamp
    validated negative overkill values to `0`. Returning the raw numeric value lets callers
    check HP accounting eligibility (`0 <= raw <= max_health`) before rounding.
    """
    if v is None:
        return 0, 0.0
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise ReplayResultsError("invalid_number:remained_hp")
    if isinstance(v, float) and not math.isfinite(v):
        raise ReplayResultsError("non_finite_number:remained_hp")
    if v < -MAX_PLAYER_HEALTH or v > MAX_PLAYER_HEALTH:
        raise ReplayResultsError("value_out_of_bounds:remained_hp")
    rounded = v if isinstance(v, int) else int(round(v))
    return (0 if rounded < 0 else rounded), float(v)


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


def _bounded_float(v: Any, *, field: str, max_val: float) -> float:
    f = _finite_num(v, field=field)
    if f > max_val:
        raise ReplayResultsError(f"value_out_of_bounds:{field}")
    return f


def _opt_context_int(common: dict[str, Any], name: str) -> int | None:
    if name not in common or common[name] is None:
        return None
    return _bounded_int(common[name], field=name, min_val=-1, max_val=MAX_CONTEXT_ID)


def _is_rolled_up_variant(key: str, indices: dict[str, int]) -> bool:
    """Return True if `key` is a sub-variant already included in an aggregate field present in `indices`."""
    alias_parent = _AGGREGATE_VARIANT_ALIASES.get(key)
    if alias_parent is not None:
        return alias_parent in indices
    variant = next((s for s in _VARIANT_SUFFIXES if key.endswith(s)), None)
    return bool(variant and key[: -len(variant)] in indices)


def _counted_damage_keys(indices: dict[str, int]) -> list[str]:
    keys: list[str] = []
    for k in indices:
        if not k.startswith("damage_") or k.startswith(_NON_SHIP_DAMAGE_PREFIXES):
            continue
        if _is_rolled_up_variant(k, indices):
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
        if _is_rolled_up_variant(k, indices):
            continue
        keys.append(k)
    return keys


def _received_category(key: str) -> str:
    return _category(key.removeprefix("received_"))


def _resolve_killer_weapon(weapon_id: Any) -> str | None:
    if weapon_id is None or isinstance(weapon_id, bool) or not isinstance(weapon_id, int):
        return None
    return KILLER_WEAPON_ID_MAP.get(weapon_id)


def _resolve_finish_reason(win_type_id: int | None, constants: dict[str, Any]) -> str | None:
    if win_type_id is None:
        return None
    reasons = constants.get("FINISH_REASONS")
    if not isinstance(reasons, dict):
        return None
    entry = reasons.get(str(win_type_id))
    name = str(entry or "").upper() if isinstance(entry, str) else ""
    return name if name in FINISH_REASON_ALLOWLIST else None


def _extract_received_threat_subtypes(row: list[Any], indices: dict[str, int]) -> dict[str, int]:
    """Non-double-counted threat sub-channels (sub homing torps, Dutch/ASW airstrikes, CV air, DoT)."""
    def val(k: str) -> int:
        if k not in indices:
            return 0
        return int(round(_finite_num(row[indices[k]], field=k)))

    out: dict[str, int] = {}
    sub_torp = val("received_damage_tpd_alter")
    surf_torp = val("received_damage_tpd_normal")
    deep_torp = val("received_damage_tpd_deep")
    dutch_air = val("received_damage_bomb_airsupport")
    asw_air = val("received_damage_adbomb") or val("received_damage_dbomb_airsupport")
    airsupport_sum = (
        val("received_damage_bomb_airsupport")
        + val("received_damage_tbomb_airsupport")
        + val("received_damage_rocket_airsupport")
        + val("received_damage_skip_airsupport")
    )
    air_parent_sum = (
        val("received_damage_bomb")
        + val("received_damage_tbomb")
        + val("received_damage_rocket")
        + val("received_damage_skip")
    )
    cv_air = max(0, air_parent_sum - airsupport_sum)
    fire = val("received_damage_fire")
    flood = val("received_damage_flood")
    mine = val("received_damage_sea_mine")

    for k, v in (
        ("sub_homing_torp", sub_torp),
        ("surface_torp", surf_torp),
        ("deepwater_torp", deep_torp),
        ("dutch_airstrike", dutch_air),
        ("asw_airstrike", asw_air),
        ("cv_aircraft", cv_air),
        ("fire", fire),
        ("flood", flood),
        ("sea_mine", mine),
    ):
        if v > 0:
            out[k] = min(v, MAX_PLAYER_DAMAGE)
    return out


def _extract_interactions_dealt(
    raw_interactions: Any,
    cvid: list[str],
    *,
    expected_total_damage: int,
    team_damage: int,
) -> list[dict[str, Any]] | None:
    """Parse sparse per-target interaction rows; returns None if malformed or sum check fails."""
    if not isinstance(raw_interactions, dict) or not raw_interactions or not cvid:
        return None
    idx = {name: i for i, name in enumerate(cvid)}
    dmg_keys = _counted_damage_keys(idx)
    if not dmg_keys:
        return None

    edges: list[dict[str, Any]] = []
    sum_dmg = 0
    for target_key, entry in raw_interactions.items():
        if not isinstance(entry, list):
            return None
        try:
            target_veh_id = int(target_key)
        except (TypeError, ValueError):
            continue
        by_type: dict[str, int] = {}
        t_dmg = 0
        for k in dmg_keys:
            pos = idx[k]
            if pos >= len(entry):
                continue
            v = _finite_num(entry[pos], field=f"interaction.{k}")
            if v > MAX_PLAYER_DAMAGE:
                return None
            if v > 0:
                iv = int(round(v))
                cat = _category(k)
                by_type[cat] = by_type.get(cat, 0) + iv
                t_dmg += iv

        def _int_at(name: str, row_entry: list[Any] = entry) -> int:
            pos = idx.get(name)
            if pos is None or pos >= len(row_entry) or row_entry[pos] is None:
                return 0
            return _bounded_int(row_entry[pos], field=f"interaction.{name}", max_val=MAX_PLAYER_DAMAGE)

        citadels = _int_at("citadels")
        fires = _int_at("fires")
        floods = _int_at("floods")
        scouting = _int_at("scouting_damage")
        killed_pos = idx.get("is_killed") if "is_killed" in idx else idx.get("ship_killed")
        killed = bool(entry[killed_pos]) if (killed_pos is not None and killed_pos < len(entry)) else False
        if t_dmg == 0 and scouting == 0 and not killed and citadels == 0:
            continue
        sum_dmg += t_dmg
        edge: dict[str, Any] = {
            "target_veh_id": target_veh_id,
            "damage_total": t_dmg,
            "damage_by_type": by_type,
            "killed": killed,
        }
        if citadels:
            edge["citadels"] = citadels
        if fires:
            edge["fires"] = fires
        if floods:
            edge["floods"] = floods
        if scouting:
            edge["scouting_damage"] = scouting
        edges.append(edge)

    if not edges:
        return None
    # Sanity-check sum of per-target damage vs total ship damage (including when total == 0).
    tol = max(10, int(expected_total_damage * 0.05) + team_damage)
    if sum_dmg > expected_total_damage + tol:
        return None
    edges.sort(key=lambda e: (e["damage_total"], e.get("scouting_damage", 0)), reverse=True)
    return edges[:16]


def _build_tier_a_timeline(players: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, Any] | None, list[dict[str, Any]]]:
    """Derive ordered kill_feed, first_blood, and team_alive_curve purely from Tier A public rows."""
    team_totals: dict[str, int] = {}
    deaths: list[dict[str, Any]] = []
    for p in players:
        t_key = str(p.get("team_id", 0))
        team_totals[t_key] = team_totals.get(t_key, 0) + 1
        if not p.get("survived") and int(p.get("life_time_sec") or 0) > 0:
            deaths.append(
                {
                    "t": int(p["life_time_sec"]),
                    "victim_veh_id": p.get("vehicle_id"),
                    "victim_account_db_id": int(p["account_db_id"]),
                    "victim_ship_id": int(p["ship_id"]),
                    "victim_team_id": int(p["team_id"]),
                    "killer_veh_id": p.get("killer_veh_id"),
                    "killer_db_id": p.get("killer_db_id"),
                    "weapon": p.get("killer_weapon"),
                }
            )
    deaths.sort(key=lambda d: (d["t"], d["victim_account_db_id"]))
    first_blood = deaths[0] if deaths else None

    alive = dict(team_totals)
    curve: list[dict[str, Any]] = [{"t": 0, "teams": dict(alive)}]
    for d in deaths:
        tk = str(d["victim_team_id"])
        if tk in alive:
            alive[tk] = max(0, alive[tk] - 1)
        if curve[-1]["t"] == d["t"]:
            curve[-1]["teams"] = dict(alive)
        else:
            curve.append({"t": d["t"], "teams": dict(alive)})
    return deaths, first_blood, curve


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
    crit_keys = [k for k in indices if k.startswith(("received_module_crits_", "received_module_breaks_"))]
    cvid: list[str] = constants.get("CLIENT_VEH_INTERACTION_DETAILS") or []

    players: list[dict[str, Any]] = []
    interactions_by_account: dict[str, list[dict[str, Any]]] = {}
    team_objectives: dict[str, dict[str, float | None]] = {}
    mismatched = 0
    for veh_key, row in ppi.items():
        if not isinstance(row, list) or len(row) <= max_index:
            raise ReplayResultsError("row_layout_mismatch")
        try:
            vehicle_id: int | None = int(veh_key)
        except (TypeError, ValueError):
            vehicle_id = None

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

        def opt_int(field: str, max_val: int, row: list[Any] = row) -> int | None:
            """`None` when this build publishes no such field, else the bounded value (0 if null)."""
            if field not in indices:
                return None
            return _bounded_int(row[indices[field]], field=field, max_val=max_val)

        def opt_float(field: str, max_val: float, row: list[Any] = row) -> float | None:
            if field not in indices:
                return None
            return _bounded_float(row[indices[field]], field=field, max_val=max_val)

        xp = _bounded_int(g("exp"), field="exp", max_val=MAX_PLAYER_XP)
        raw_xp = opt_int("raw_exp", MAX_PLAYER_XP)
        if raw_xp is not None and raw_xp > xp + RAW_XP_TOLERANCE:
            raise ReplayResultsError("value_out_of_bounds:raw_exp")
        max_health = opt_int("max_health", MAX_PLAYER_HEALTH)
        remained_hp: int | None = None
        remained_hp_raw: float | None = None
        if "remained_hp" in indices:
            remained_hp, remained_hp_raw = _parse_remained_hp(row[indices["remained_hp"]])
        team_id = _bounded_int(g("team_id"), field="team_id", max_val=MAX_TEAM_ID)
        for field, bucket in (("team_captured_points", "captured"), ("team_dropped_points", "dropped")):
            team_val = opt_float(field, float(MAX_CAPTURE_POINTS))
            if team_val is None:
                continue
            obj = team_objectives.setdefault(str(team_id), {"captured": None, "dropped": None})
            # Every teammate's row repeats the team total: dedupe, never sum across players.
            prev = obj[bucket]
            obj[bucket] = team_val if prev is None else max(prev, team_val)
        potential_keys = ["agro_art", "agro_tpd", *(k for k in ("agro_air", "agro_dbomb") if k in indices)]
        potential_breakdown: dict[str, int] = {
            "artillery": _bounded_int(g("agro_art"), field="agro_art", max_val=MAX_PLAYER_POTENTIAL),
            "torpedo": _bounded_int(g("agro_tpd"), field="agro_tpd", max_val=MAX_PLAYER_POTENTIAL),
            "aircraft": _bounded_int(g("agro_air"), field="agro_air", max_val=MAX_PLAYER_POTENTIAL)
            if "agro_air" in indices
            else 0,
            "depth_charge": _bounded_int(g("agro_dbomb"), field="agro_dbomb", max_val=MAX_PLAYER_POTENTIAL)
            if "agro_dbomb" in indices
            else 0,
        }
        recv_breakdown: dict[str, int] = {}
        for rk in recv_keys:
            rv_num = _finite_num(g(rk), field=rk)
            if rv_num > MAX_PLAYER_DAMAGE:
                raise ReplayResultsError(f"value_out_of_bounds:{rk}")
            if rv_num > 0:
                rcat = _received_category(rk)
                recv_breakdown[rcat] = recv_breakdown.get(rcat, 0) + int(round(rv_num))
        damage_received_total = _bounded_sum(
            [g(k) for k in recv_keys], field="damage_received", max_val=MAX_PLAYER_DAMAGE
        )
        # Only derive a lower bound on repaired HP for ordinary rows (`0 <= raw_remained_hp <= max_health`,
        # checked before rounding). When raw HP exceeded recorded `max_health` (e.g., Arms Race / HP buffs
        # or fractional overflow) or went negative (overkill), HP accounting cannot guarantee a lower bound.
        healed_hp_min: int | None = None
        if (
            max_health is not None
            and max_health > 0
            and remained_hp is not None
            and remained_hp_raw is not None
            and 0.0 <= remained_hp_raw <= float(max_health)
        ):
            healed_hp_min = max(0, damage_received_total - (max_health - remained_hp))
        received_threat_subtypes = _extract_received_threat_subtypes(row, indices)
        received_module_crits: dict[str, int] = {}
        for ck in crit_keys:
            cv = _bounded_int(g(ck), field=ck, max_val=MAX_RIBBON_VALUE)
            if cv > 0:
                short = ck.removeprefix("received_module_")
                received_module_crits[short] = cv
        killer_veh_id = (
            _bounded_int(
                g("killer_veh_id"), field="killer_veh_id", min_val=MIN_ACCOUNT_DB_ID, max_val=MAX_SQLITE_INT
            )
            if "killer_veh_id" in indices
            else None
        )
        is_alive = bool(g("is_alive"))
        killer_weapon = (
            _resolve_killer_weapon(g("killer_weapon"))
            if (not is_alive and "killer_weapon" in indices)
            else None
        )
        account_db_id_val = _bounded_int(
            g("account_db_id"),
            field="account_db_id",
            min_val=MIN_ACCOUNT_DB_ID,
            max_val=MAX_SQLITE_INT,
        )
        team_damage_val = opt_int("team_damage", MAX_PLAYER_DAMAGE) or 0
        if "interactions" in indices and cvid:
            try:
                edges = _extract_interactions_dealt(
                    g("interactions"),
                    cvid,
                    expected_total_damage=total,
                    team_damage=team_damage_val,
                )
            except ReplayResultsError:
                edges = None
            if edges:
                interactions_by_account[str(account_db_id_val)] = edges

        players.append(
            {
                "account_db_id": account_db_id_val,
                "vehicle_id": vehicle_id,
                "name": name,
                "clan_tag": str(clan_tag_val or ""),
                "ship_id": _bounded_int(g("vehicle_type_id"), field="vehicle_type_id", max_val=MAX_SQLITE_INT),
                "team_id": team_id,
                "is_hidden": bool(g("is_hidden")) if "is_hidden" in indices else False,
                "damage": total,
                "frags": _bounded_int(g("ships_killed"), field="ships_killed", max_val=MAX_PLAYER_FRAGS),
                "xp": xp,
                "raw_xp": raw_xp,
                "spotting": _bounded_int(g("scouting_damage"), field="scouting_damage", max_val=MAX_PLAYER_DAMAGE),
                "potential": _bounded_sum(
                    [g(k) for k in potential_keys], field="potential", max_val=MAX_PLAYER_POTENTIAL
                ),
                "potential_breakdown": potential_breakdown,
                "planes": _bounded_sum([g(k) for k in plane_keys], field="planes", max_val=MAX_PLAYER_PLANES),
                "survived": is_alive,
                "life_time_sec": _bounded_int(
                    g("life_time_sec"), field="life_time_sec", max_val=MAX_BATTLE_DURATION_SEC
                ),
                "damage_received": damage_received_total,
                "received_damage_breakdown": recv_breakdown,
                "received_threat_subtypes": received_threat_subtypes,
                "healed_hp_min": healed_hp_min,
                "max_health": max_health,
                "remained_hp": remained_hp,
                "capture_points": _bounded_int(
                    g("capture_points"), field="capture_points", max_val=MAX_CAPTURE_POINTS
                )
                if "capture_points" in indices
                else 0,
                "dropped_capture_points": opt_int("dropped_capture_points", MAX_CAPTURE_POINTS) or 0,
                # Domination base capture / defense points (the legacy fields above stay 0 there).
                "cp_capture_points": opt_float("cp_capture_points", float(MAX_CAPTURE_POINTS)),
                "cp_dropped_points": opt_float("cp_dropped_points", float(MAX_CAPTURE_POINTS)),
                # A present-but-null cp column normalises to 0.0 (kept for fingerprint stability); flag it
                # so it never counts as a proven zero for the neutral objectives rule.
                "cp_objectives_null": any(
                    f in indices and row[indices[f]] is None for f in ("cp_capture_points", "cp_dropped_points")
                ),
                "first_ships_spotted_by_ship": opt_int("first_ships_spotted_by_ship", MAX_PLAYERS),
                "first_ships_spotted_by_plane": opt_int("first_ships_spotted_by_plane", MAX_PLAYERS),
                "tpds_spotted": opt_int("tpds_spotted", MAX_TPDS_SPOTTED),
                "prebattle_id": opt_int("prebattle_id", MAX_SQLITE_INT),
                "killer_db_id": _bounded_int(
                    g("killer_db_id"), field="killer_db_id", min_val=MIN_ACCOUNT_DB_ID, max_val=MAX_SQLITE_INT
                )
                if "killer_db_id" in indices
                else None,
                "killer_veh_id": killer_veh_id,
                "killer_weapon": killer_weapon,
                "received_module_crits": received_module_crits,
                "team_damage": team_damage_val,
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

    priv_flags = _private_status_flags(raw, constants)
    if priv_flags["is_afk"] or priv_flags["is_leaver"]:
        for p in players:
            if p["account_db_id"] == uploader:
                if priv_flags["is_afk"]:
                    p["is_afk"] = True
                if priv_flags["is_leaver"]:
                    p["is_leaver"] = True
                break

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

    scenario_raw = common.get("scenario_name")
    win_type_id = _opt_context_int(common, "win_type_id")
    battle_context: dict[str, Any] = {
        "scenario_name": scenario_raw[:MAX_SCENARIO_NAME_LEN] if isinstance(scenario_raw, str) else None,
        **{name: _opt_context_int(common, name) for name in _COMMON_CONTEXT_INT_FIELDS},
        "finish_reason": _resolve_finish_reason(win_type_id, constants),
        "team_objectives": team_objectives,
    }
    xp_verified = _verify_xp_multiplier(
        players, winner_team_id=winner_team_id, game_mode=battle_context.get("game_mode")
    )
    kill_feed, first_blood, team_alive_curve = _build_tier_a_timeline(players)
    perspectives: dict[str, Any] = {}
    if interactions_by_account:
        perspectives[str(uploader)] = {"interactions_dealt": interactions_by_account}

    return {
        "normalization_version": NORMALIZATION_VERSION,
        "arena_unique_id": arena_unique_id,
        "start_dt": start_dt,
        "duration_sec": duration_sec,
        "winner_team_id": winner_team_id,
        "uploader_account_db_id": uploader,
        "players": players,
        "private": {str(uploader): _private_earnings(raw, constants)},
        "perspectives": perspectives,
        "kill_feed": kill_feed,
        "first_blood": first_blood,
        "team_alive_curve": team_alive_curve,
        "damage_mismatches": mismatched,
        "battle_context": battle_context,
        "xp_verified": xp_verified,
    }


def _private_status_flags(raw: dict[str, Any], constants: dict[str, Any]) -> dict[str, bool]:
    out = {"is_afk": False, "is_leaver": False}
    pdl = raw.get("privateDataList")
    pidx = constants.get("PLAYER_PRIVATE_RESULTS_INDICES") or {}
    if not isinstance(pdl, list):
        return out
    for key in ("is_afk", "is_leaver"):
        idx = pidx.get(key)
        if isinstance(idx, int) and 0 <= idx < len(pdl) and bool(pdl[idx]):
            out[key] = True
    return out


def _verify_xp_multiplier(
    players: list[dict[str, Any]],
    *,
    winner_team_id: int | None,
    game_mode: int | None,
) -> bool:
    """Verify scoreboard exp vs raw_exp follows WoWS 1.0x loss / 1.5x win multiplier in Random/PvP."""
    with_raw = [p for p in players if p.get("raw_xp") is not None and int(p.get("raw_xp") or 0) > 0]
    if len(with_raw) < 4:
        return False
    if winner_team_id is None or winner_team_id < 0 or game_mode not in (None, 7):
        return True
    mismatches = 0
    for p in with_raw:
        xp = int(p.get("xp") or 0)
        raw_xp = int(p.get("raw_xp") or 0)
        if xp == 0 and (p.get("is_afk") or p.get("is_leaver")):
            continue
        raw_team_id = p.get("team_id")
        is_winner = raw_team_id is not None and int(raw_team_id) == int(winner_team_id)
        expected_xp = raw_xp * 1.5 if is_winner else float(raw_xp)
        slack = max(3.0, expected_xp * 0.03)
        if abs(xp - expected_xp) > slack:
            mismatches += 1
    return mismatches <= max(1, int(len(with_raw) * 0.15))


def verify_results_xp_multiplier(results: dict[str, Any]) -> bool | None:
    """Resolve `xp_verified` for normalized replay results, healing older v2/v3 team-0 rows at read time."""
    players = results.get("players") or []
    with_raw = [p for p in players if p.get("raw_xp") is not None and int(p.get("raw_xp") or 0) > 0]
    if len(with_raw) >= 4 and (_version(results) < 4 or "xp_verified" not in results):
        battle_ctx = results.get("battle_context")
        game_mode = battle_ctx.get("game_mode") if isinstance(battle_ctx, dict) else None
        return _verify_xp_multiplier(
            players,
            winner_team_id=results.get("winner_team_id"),
            game_mode=game_mode,
        )
    if "xp_verified" in results:
        return bool(results["xp_verified"])
    return None


def canonical_public_fingerprint(normalized: dict[str, Any]) -> str:
    """Deterministic hash of normalized public battle results (frozen to explicit v4 allowlist).

    Never hashes v5+ enrichment or perspective-scoped fields so squadmate uploads with richer
    or perspective-specific telemetry never trigger false HTTP 409 conflicts.
    """
    sorted_players = sorted(
        (
            {k: p[k] for k in V4_FINGERPRINT_PLAYER_FIELDS if k in p}
            for p in (normalized.get("players") or [])
        ),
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


def _safe_econ_factor(v: Any, default: float = 1.0, *, lo: float = 0.0, hi: float = 10.0) -> float:
    if v is None or isinstance(v, bool) or not isinstance(v, (int, float)):
        return default
    f = float(v)
    if not math.isfinite(f):
        return default
    return max(lo, min(hi, f))


_ECON_SOURCE_RE = re.compile(r"[A-Z0-9_]{1,64}")
MAX_ECON_ITEMS = 24


def _econ_source(raw: Any) -> str:
    """Bounded id for a client-supplied economics modifier source.

    String ids (FIRST_WIN, CLAN_SUPPLY_BONUS) are kept when they are plain ASCII; numeric game item ids
    (camo boosts, bonus packages, signals) become `ITEM:<id>` so their in-game name can be looked up.
    """
    if isinstance(raw, int) and not isinstance(raw, bool) and 0 < raw < (1 << 40):
        return f"ITEM:{raw}"
    s = raw if isinstance(raw, str) else ""
    if s.isdigit() and 0 < len(s) <= 13:
        return f"ITEM:{int(s)}"
    return s if _ECON_SOURCE_RE.fullmatch(s) else "OTHER"


def _econ_flat(v: Any) -> int:
    if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(float(v)):
        return max(-MAX_PRIVATE_CREDITS, min(MAX_PRIVATE_CREDITS, int(round(float(v)))))
    return 0


def _subtotal_bonus_items(entry: Any, base_val: int) -> list[dict[str, Any]]:
    """Applied WoWS subtotal_economics modifiers (`base`, `mod`, `sse`) with client ceil rounding.

    Display rows are capped at MAX_ECON_ITEMS; anything beyond is folded into one `OTHER` row so
    the sum of the rows always equals the bonus total.
    """
    if not isinstance(entry, dict) or base_val <= 0:
        return []
    items: list[dict[str, Any]] = []
    for bucket_name in ("base", "mod", "sse"):
        bucket = entry.get(bucket_name)
        if not isinstance(bucket, list):
            continue
        for item in bucket:
            if not isinstance(item, (list, tuple)) or len(item) < 3:
                continue
            if not item[2]:
                continue
            factor = _safe_econ_factor(item[1], default=0.0, lo=-1.0, hi=100.0)
            flat = _econ_flat(item[3]) if len(item) >= 4 else 0
            amount = 0
            if factor > 0:
                amount = math.ceil(base_val * factor)
            elif factor < 0:
                amount = int(round(base_val * factor))
            amount += flat
            items.append(
                {"source": _econ_source(item[0]), "bucket": bucket_name, "factor": round(factor, 4), "amount": amount}
            )
    if len(items) > MAX_ECON_ITEMS:
        keep = items[: MAX_ECON_ITEMS - 1]
        rest = items[MAX_ECON_ITEMS - 1 :]
        keep.append({"source": "OTHER", "bucket": "mod", "factor": None, "amount": sum(i["amount"] for i in rest)})
        items = keep
    return items


def _sum_subtotal_bonuses(entry: Any, base_val: int) -> int:
    """Sum applied WoWS subtotal_economics modifiers (`base`, `mod`, `sse`) matching client ceil rounding."""
    return sum(i["amount"] for i in _subtotal_bonus_items(entry, base_val))


def _private_earnings(raw: dict[str, Any], constants: dict[str, Any]) -> dict[str, Any]:
    """Uploader-only net credits, total ship XP & free XP (premium, boosters & service costs) + breakdown.

    The breakdown is produced in the same pass as the totals, so every row list always reconciles
    with its stored total. Falls back to `init_economics` base values when `common_economics` is
    absent (e.g. stripped fixtures), in which case no breakdown is attached.
    """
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

    def _init_int(key: str, max_val: int) -> int | None:
        pos = iidx.get(key)
        if pos is None or pos >= len(init) or init[pos] is None:
            return None
        return _bounded_int(init[pos], field=f"private_{key}", max_val=max_val)

    init_credits = _init_int("credits", MAX_PRIVATE_CREDITS)
    init_exp = _init_int("exp", MAX_PRIVATE_XP)

    cidx = constants.get("COMMON_ECONOMICS_INDICES") or {}
    sidx = constants.get("SUBTOTAL_ECONOMICS_INDICES") or {}
    com_pos = pidx.get("common_economics")
    com = pdl[com_pos] if com_pos is not None and com_pos < len(pdl) else None
    sub_pos = pidx.get("subtotal_economics")
    sub = pdl[sub_pos] if sub_pos is not None and sub_pos < len(pdl) else None

    if not isinstance(com, list) or not cidx:
        out["credits"] = init_credits
        out["xp"] = init_exp
        return out

    def _com_val(key: str) -> Any:
        pos = cidx.get(key)
        return com[pos] if pos is not None and pos < len(com) else None

    def _com_int(key: str, max_val: int) -> int:
        v = _com_val(key)
        if v is None:
            return 0
        return _bounded_int(v, field=f"private_{key}", max_val=max_val)

    def _sub_entry(key: str) -> Any:
        if isinstance(sub, list) and key in sidx and sidx[key] < len(sub):
            return sub[sidx[key]]
        return None

    prem_pos = pidx.get("premium_type")
    prem_raw = pdl[prem_pos] if prem_pos is not None and prem_pos < len(pdl) else 0
    prem_type = prem_raw if isinstance(prem_raw, int) and not isinstance(prem_raw, bool) and 0 <= prem_raw <= 2 else 0

    breakdown: dict[str, Any] = {"premium_type": prem_type}

    if init_credits is not None:
        credits_pen = _init_int("credits_penalty", MAX_PRIVATE_CREDITS) or 0
        credits_comp = _init_int("credits_compensation", MAX_PRIVATE_CREDITS) or 0
        credits_base = max(0, init_credits - credits_pen) + credits_comp
        credits_enabled = _com_val("credits_enabled")
        cf = 1.0
        if credits_enabled is False:
            after_prem_credits = 0
        else:
            if prem_type == 2:
                cf = _safe_econ_factor(_com_val("wows_premium_credits_factor"), default=1.5)
            elif prem_type == 1:
                cf = _safe_econ_factor(_com_val("premium_credits_factor"), default=1.5)
            after_prem_credits = int(round(credits_base * cf))

        credit_items = _subtotal_bonus_items(_sub_entry("credits"), after_prem_credits)
        credit_bonuses = sum(it["amount"] for it in credit_items)

        service_enabled = _com_val("ship_service_enabled")
        costs = {
            "repair": 0 if service_enabled is False else _com_int("auto_repair_credits", MAX_PRIVATE_CREDITS),
            "ammo": _com_int("auto_load_credits", MAX_PRIVATE_CREDITS),
            "camo": _com_int("auto_camo_credits", MAX_PRIVATE_CREDITS),
            "signals": _com_int("auto_signals_credits", MAX_PRIVATE_CREDITS),
            "boosters": _com_int("auto_boost_credits", MAX_PRIVATE_CREDITS),
        }
        discounts: list[dict[str, Any]] = []
        rep_list = _com_val("auto_repair_list")
        if isinstance(rep_list, list):
            for item in rep_list[:MAX_ECON_ITEMS]:
                if isinstance(item, (list, tuple)) and len(item) >= 3 and item[2]:
                    f = _safe_econ_factor(item[1], default=0.0, lo=-1.0, hi=1.0)
                    if f != 0.0:
                        discounts.append({"source": _econ_source(item[0]), "factor": round(f, 4)})
        net_credits = after_prem_credits + credit_bonuses - sum(costs.values())
        out["credits"] = max(-MAX_PRIVATE_CREDITS, min(MAX_PRIVATE_CREDITS, net_credits))
        eff_pen = init_credits - max(0, init_credits - credits_pen)
        prem_amt = after_prem_credits - credits_base if credits_enabled is not False else 0
        shown = init_credits - eff_pen + credits_comp + prem_amt + credit_bonuses - sum(costs.values())
        breakdown["credits"] = {
            "base": init_credits,
            "penalty": eff_pen,
            "compensation": credits_comp,
            "enabled": credits_enabled is not False,
            "premium_type": prem_type,
            "premium_factor": round(cf, 4),
            "premium_amount": prem_amt,
            "bonuses": credit_items,
            "costs": costs,
            "repair_discounts": discounts,
            # Disabled earnings / bound clamps: rows always sum exactly to `net`.
            "adjustment": out["credits"] - shown,
            "net": out["credits"],
        }

    if init_exp is not None:
        exp_pen = _init_int("exp_penalty", MAX_PRIVATE_XP) or 0
        exp_base = max(0, init_exp - exp_pen)
        exp_enabled = _com_val("exp_enabled")
        xf = 1.0
        if exp_enabled is False:
            after_prem_xp = 0
        else:
            if prem_type == 2:
                xf = _safe_econ_factor(_com_val("wows_premium_exp_factor"), default=1.65)
            elif prem_type == 1:
                xf = _safe_econ_factor(_com_val("premium_exp_factor"), default=1.5)
            after_prem_xp = int(round(exp_base * xf))

        xp_items = _subtotal_bonus_items(_sub_entry("ship_exp"), after_prem_xp)
        total_xp = after_prem_xp + sum(it["amount"] for it in xp_items)
        out["xp"] = max(0, min(MAX_PRIVATE_XP, total_xp))
        xp_pen_eff = init_exp - exp_base
        xp_prem_amt = after_prem_xp - exp_base if exp_enabled is not False else 0
        xp_shown = init_exp - xp_pen_eff + xp_prem_amt + sum(it["amount"] for it in xp_items)
        breakdown["xp"] = {
            "base": init_exp,
            "penalty": xp_pen_eff,
            "enabled": exp_enabled is not False,
            "premium_type": prem_type,
            "premium_factor": round(xf, 4),
            "premium_amount": xp_prem_amt,
            "bonuses": xp_items,
            "adjustment": out["xp"] - xp_shown,
            "total": out["xp"],
        }

        # Free XP: premium-adjusted base XP x free_exp_factor, then its own subtotal bonuses.
        free_enabled = _com_val("free_exp_enabled")
        free_factor_raw = _com_val("free_exp_factor")
        if free_enabled is False:
            out["free_xp"] = 0
            breakdown["free_xp"] = {
                "base": 0, "factor": 0.0, "enabled": False, "bonuses": [], "adjustment": 0, "total": 0,
            }
        elif isinstance(free_factor_raw, (int, float)) and not isinstance(free_factor_raw, bool):
            ff = _safe_econ_factor(free_factor_raw, default=0.0, lo=0.0, hi=1.0)
            free_base = int(round(after_prem_xp * ff))
            free_items = _subtotal_bonus_items(_sub_entry("free_exp"), free_base)
            free_total = max(0, min(MAX_PRIVATE_XP, free_base + sum(it["amount"] for it in free_items)))
            out["free_xp"] = free_total
            breakdown["free_xp"] = {
                "base": free_base,
                "factor": round(ff, 4),
                "enabled": True,
                "bonuses": free_items,
                "adjustment": free_total - (free_base + sum(it["amount"] for it in free_items)),
                "total": free_total,
            }

    if "credits" in breakdown or "xp" in breakdown:
        out["breakdown"] = breakdown
    return out


_PRIVATE_CURRENCIES: tuple[str, ...] = ("credits", "xp", "free_xp")


def _merge_private_earnings(cur: dict[str, Any], inc: dict[str, Any]) -> dict[str, Any]:
    """Per currency: a non-null incoming total wins together with its own breakdown section."""
    out: dict[str, Any] = {}
    cur_bd = cur.get("breakdown") if isinstance(cur.get("breakdown"), dict) else {}
    inc_bd = inc.get("breakdown") if isinstance(inc.get("breakdown"), dict) else {}
    bd: dict[str, Any] = {}
    for c in _PRIVATE_CURRENCIES:
        src, src_bd = (inc, inc_bd) if inc.get(c) is not None else (cur, cur_bd)
        if src.get(c) is not None or c in ("credits", "xp"):
            out[c] = src.get(c)
        if c in src_bd:
            bd[c] = src_bd[c]
    if bd:
        # premium_type also lives in each currency section; the top-level copy follows credits.
        prem_src = inc_bd if inc.get("credits") is not None else cur_bd
        if prem_src.get("premium_type") is not None:
            bd["premium_type"] = prem_src["premium_type"]
        out["breakdown"] = bd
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
    if _version(existing) == _version(incoming):
        if canonical_public_fingerprint(existing) != canonical_public_fingerprint(incoming):
            raise ReplayConflictError("replay_public_results_conflict")
    elif not _same_battle(existing, incoming):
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
            # Never erase an already-known value with None from a sparse upload.
            merged_private[k] = _merge_private_earnings(cur_earn, inc_earn)
    merged["private"] = merged_private
    merged_perspectives: dict[str, Any] = {
        k: copy.deepcopy(v) for k, v in (existing.get("perspectives") or {}).items() if isinstance(v, dict)
    }
    for k, inc_p in (incoming.get("perspectives") or {}).items():
        if not isinstance(inc_p, dict):
            continue
        cur_p = merged_perspectives.get(k)
        if cur_p is None:
            merged_perspectives[k] = copy.deepcopy(inc_p)
        else:
            cur_int = dict(cur_p.get("interactions_dealt") or {})
            for aid, edges in (inc_p.get("interactions_dealt") or {}).items():
                if edges and not cur_int.get(aid):
                    cur_int[aid] = copy.deepcopy(edges)
            if cur_int:
                cur_p["interactions_dealt"] = cur_int
    if merged_perspectives:
        merged["perspectives"] = merged_perspectives
    prev_ids = existing.get("uploader_account_db_ids")
    if isinstance(prev_ids, list) and prev_ids:
        ids = {int(x) for x in prev_ids}
    elif existing.get("uploader_account_db_id") is not None:
        ids = {int(existing["uploader_account_db_id"])}
    else:
        ids = set()
    ids.add(inc_id)
    merged["uploader_account_db_ids"] = sorted(ids)
    if _version(incoming) >= _version(existing) and _same_battle(existing, incoming):
        _backfill_newer_normalization(merged, existing, incoming)
    return merged


def _version(results: dict[str, Any]) -> int:
    v = results.get("normalization_version")
    return v if isinstance(v, int) and not isinstance(v, bool) else 1


def _same_battle(existing: dict[str, Any], incoming: dict[str, Any]) -> bool:
    """Immutable facts (roster, winner, duration, per-player damage) agree between both uploads."""
    if existing.get("winner_team_id") != incoming.get("winner_team_id"):
        return False
    if existing.get("duration_sec") != incoming.get("duration_sec"):
        return False
    old_rows = existing.get("players") or []
    new_rows = incoming.get("players") or []
    if len(old_rows) != len(new_rows):
        return False
    try:
        old = {int(p["account_db_id"]): p for p in old_rows}
        new = {int(p["account_db_id"]): p for p in new_rows}
    except (KeyError, TypeError, ValueError):
        return False
    if old.keys() != new.keys() or len(old) != len(old_rows):
        return False
    return all(
        old[k].get("damage") == new[k].get("damage")
        and old[k].get("frags") == new[k].get("frags")
        and old[k].get("xp") == new[k].get("xp")
        and old[k].get("ship_id") == new[k].get("ship_id")
        and old[k].get("team_id") == new[k].get("team_id")
        for k in old
    )


def _backfill_newer_normalization(
    merged: dict[str, Any], existing: dict[str, Any], incoming: dict[str, Any]
) -> None:
    """Fill public fields an older normalizer never extracted and refresh recomputed derived fields."""
    old_ver = _version(existing)
    new_ver = _version(incoming)
    new_by_id = {int(p["account_db_id"]): p for p in incoming.get("players") or []}
    players: list[dict[str, Any]] = []
    for row in existing.get("players") or []:
        src = new_by_id.get(int(row["account_db_id"])) or {}
        out = dict(row)
        for field in V2_PLAYER_BACKFILL_FIELDS:
            if out.get(field) is None and field in src:
                out[field] = src[field]
        for field in V2_PLAYER_RECOMPUTED_FIELDS:
            if field in src:
                out[field] = src[field]
        if old_ver < 3 <= new_ver:
            for field in V3_PLAYER_RECOMPUTED_FIELDS:
                if field in src:
                    out[field] = copy.deepcopy(src[field]) if isinstance(src[field], dict) else src[field]
        if new_ver >= 5:
            for field in V5_PLAYER_BACKFILL_FIELDS:
                if field == "healed_hp_min" and old_ver >= 5:
                    # Preserve suppressed `healed_hp_min = None` across same-version merges in either order
                    # (e.g. a clamped negative-overkill upload merging with a genuine-zero upload).
                    if "healed_hp_min" in src and (
                        out.get("healed_hp_min") is None or src.get("healed_hp_min") is None
                    ):
                        out["healed_hp_min"] = None
                    continue
                cur_val = out.get(field)
                inc_val = src.get(field)
                if inc_val is not None and (cur_val is None or (isinstance(cur_val, dict) and not cur_val and inc_val)):
                    out[field] = copy.deepcopy(inc_val) if isinstance(inc_val, (dict, list)) else inc_val
        if old_ver < 6 <= new_ver:
            for field in V6_PLAYER_RECOMPUTED_FIELDS:
                if field in src:
                    out[field] = copy.deepcopy(src[field]) if isinstance(src[field], dict) else src[field]
        players.append(out)
    merged["players"] = players
    if old_ver < 3 <= new_ver and "damage_mismatches" in incoming:
        merged["damage_mismatches"] = incoming["damage_mismatches"]
    if not merged.get("battle_context") and incoming.get("battle_context"):
        merged["battle_context"] = incoming["battle_context"]
    elif (
        isinstance(merged.get("battle_context"), dict)
        and isinstance(incoming.get("battle_context"), dict)
        and not merged["battle_context"].get("finish_reason")
        and incoming["battle_context"].get("finish_reason")
    ):
        merged["battle_context"] = {
            **merged["battle_context"],
            "finish_reason": incoming["battle_context"]["finish_reason"],
        }
    for key in ("kill_feed", "first_blood", "team_alive_curve"):
        if (not merged.get(key) or (old_ver < 6 <= new_ver and key in ("kill_feed", "first_blood"))) and incoming.get(key):
            merged[key] = copy.deepcopy(incoming[key])
    if "xp_verified" in incoming:
        merged["xp_verified"] = incoming["xp_verified"]
    merged["normalization_version"] = max(old_ver, new_ver)
