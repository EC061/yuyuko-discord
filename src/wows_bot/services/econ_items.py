"""In-game names for economy bonus items referenced by replay results (camo boosts, bonus packages, flags).

Replay `subtotal_economics` modifiers name their source either with a string id (FIRST_WIN,
CLAN_SUPPLY_BONUS) or with a numeric game item id (e.g. 4249874352 = 「全局经验+2400%」). Numeric ids are
resolved through WG's public Vortex item encyclopedia (no application id needed), cached in the
`metadata` table and refreshed daily.
"""

from __future__ import annotations

import asyncio
import json
import time
from typing import Any

import httpx
from loguru import logger

VORTEX_ITEMS_URL = "https://vortex.worldofwarships.com/api/encyclopedia/en/items/"
METADATA_KEY = "econ_item_names"
REFRESH_INTERVAL_SECONDS = 24 * 3600
STARTUP_DELAY_SECONDS = 30.0
MAX_NAME_LEN = 64
_QUOTES = "\"'“”「」『』„"

# id -> {"en": ..., "zh": ...}
_NAMES: dict[int, dict[str, str]] = {}
_loaded_at = 0


def item_id_of(source: str) -> int | None:
    if isinstance(source, str) and source.startswith("ITEM:") and source[5:].isdigit():
        return int(source[5:])
    return None


def _clean(name: Any) -> str:
    s = str(name or "").strip().strip(_QUOTES).strip()
    return s[:MAX_NAME_LEN]


def names_for(sources: list[str]) -> dict[str, dict[str, str]]:
    """Known in-game names for the `ITEM:<id>` sources in `sources`."""
    out: dict[str, dict[str, str]] = {}
    for src in sources:
        iid = item_id_of(src)
        if iid is not None and iid in _NAMES:
            out[src] = _NAMES[iid]
    return out


def parse_catalog(payload: dict[str, Any]) -> dict[int, dict[str, str]]:
    """Keep exterior / economy items only (camo boosts, bonus packages, signals): {id: {en, zh}}."""
    data = payload.get("data") if isinstance(payload, dict) else None
    out: dict[int, dict[str, str]] = {}
    if not isinstance(data, dict):
        return out
    for key, item in data.items():
        if not isinstance(item, dict) or not str(key).isdigit():
            continue
        tags = item.get("tags") or []
        if "Exterior" not in tags and not any(str(t).startswith("boostType_") for t in tags):
            continue
        loc = (item.get("localization") or {}).get("mark") or (item.get("localization") or {}).get("shortmark") or {}
        en = _clean(loc.get("en"))
        # zh_sg is the wording the Chinese game client shows (matches the in-game results screen)
        zh = _clean(loc.get("zh_sg") or loc.get("zh_cn") or loc.get("zh_tw"))
        if en or zh:
            out[int(key)] = {"en": en or zh, "zh": zh or en}
    return out


def _install(names: dict[int, dict[str, str]], loaded_at: int) -> None:
    global _NAMES, _loaded_at
    _NAMES = names
    _loaded_at = loaded_at


def load_cached(db: Any) -> int:
    """Load the cached catalog from `metadata`; returns its age in seconds (huge when missing)."""
    rows = db.query("SELECT value, updated_at FROM metadata WHERE key = ?", [METADATA_KEY])
    if not rows:
        return 1 << 30
    try:
        raw = json.loads(rows[0]["value"])
        _install({int(k): v for k, v in raw.items() if isinstance(v, dict)}, int(rows[0]["updated_at"]))
    except (ValueError, TypeError) as exc:
        logger.warning("Ignoring corrupt econ item cache: {}", exc)
        return 1 << 30
    return max(0, int(time.time()) - int(rows[0]["updated_at"]))


def _save(db: Any, names: dict[int, dict[str, str]]) -> None:
    now = int(time.time())
    with db.transaction() as tx:
        tx.execute(
            """
            INSERT INTO metadata (key, value, updated_at) VALUES (?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
            """,
            [METADATA_KEY, json.dumps({str(k): v for k, v in names.items()}, ensure_ascii=False), now],
        )
    _install(names, now)


async def refresh(db: Any, client: httpx.AsyncClient | None = None) -> int:
    """Download the Vortex item catalog and cache economy item names; returns the number kept."""
    own = client is None
    http = client or httpx.AsyncClient(timeout=httpx.Timeout(60.0, connect=10.0))
    try:
        resp = await http.get(VORTEX_ITEMS_URL)
        if resp.status_code != 200:
            logger.warning("Vortex items HTTP {}", resp.status_code)
            return 0
        names = await asyncio.to_thread(parse_catalog, resp.json())
        if names:
            await asyncio.to_thread(_save, db, names)
        logger.info("Cached {} economy item names from Vortex", len(names))
        return len(names)
    finally:
        if own:
            await http.aclose()


async def refresh_loop(db: Any, shutdown_event: asyncio.Event) -> None:
    """Load the cache now, refresh when it's older than a day, then daily."""
    try:
        age = await asyncio.to_thread(load_cached, db)
    except Exception as exc:  # pragma: no cover - defensive
        logger.warning("Econ item cache load failed: {}", exc)
        age = 1 << 30
    # Short startup grace period, then refresh if the cache is missing or stale.
    delay = STARTUP_DELAY_SECONDS if age >= REFRESH_INTERVAL_SECONDS else float(REFRESH_INTERVAL_SECONDS - age)
    while not shutdown_event.is_set():
        try:
            await asyncio.wait_for(shutdown_event.wait(), timeout=max(STARTUP_DELAY_SECONDS, delay))
            return
        except TimeoutError:
            pass
        try:
            await refresh(db)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("Econ item name refresh failed ({}): {}", type(exc).__name__, exc)
        delay = float(REFRESH_INTERVAL_SECONDS)
