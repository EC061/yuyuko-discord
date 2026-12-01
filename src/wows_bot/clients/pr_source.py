"""Fetch canonical WoWS Numbers PR expected ship values (with local fallback)."""

from __future__ import annotations

import hashlib
import json
import math
import time
from dataclasses import dataclass
from pathlib import Path

import httpx
from loguru import logger

from wows_bot.services.pr import ExpectedShipValues


@dataclass(frozen=True, slots=True)
class PRFetchResult:
    values: dict[int, ExpectedShipValues]
    source: str
    is_fallback: bool
    fetched_at: int
    content_hash: str


class PRSourceClient:
    def __init__(self, url: str, fallback_file: Path | None = None, timeout: float = 20.0) -> None:
        self.url = url
        self.fallback_file = fallback_file
        self._client = httpx.AsyncClient(timeout=timeout)

    async def aclose(self) -> None:
        await self._client.aclose()

    async def fetch_expected_values(self) -> dict[int, ExpectedShipValues]:
        return (await self.fetch_expected_values_with_meta()).values

    async def fetch_expected_values_with_meta(self) -> PRFetchResult:
        try:
            resp = await self._client.get(self.url)
            resp.raise_for_status()
            raw = resp.json()
            parsed = self._parse_payload(raw)
            if parsed:
                logger.info("Synced {} ship PR expected values from {}", len(parsed), self.url)
                return self._fetch_result(parsed, is_fallback=False)
        except Exception as exc:
            logger.warning("Failed to fetch PR expected values from {}: {}", self.url, exc)

        if self.fallback_file and self.fallback_file.exists():
            raw = json.loads(self.fallback_file.read_text(encoding="utf-8"))
            parsed = self._parse_payload(raw)
            logger.info("Loaded {} ship PR expected values from fallback {}", len(parsed), self.fallback_file)
            return self._fetch_result(parsed, is_fallback=True)
        return self._fetch_result({}, is_fallback=False)

    @staticmethod
    def _fetch_result(
        values: dict[int, ExpectedShipValues], *, is_fallback: bool
    ) -> PRFetchResult:
        rows = [
            (ship_id, value.average_damage, value.average_frags, value.win_rate)
            for ship_id, value in sorted(values.items())
        ]
        content_hash = hashlib.sha256(json.dumps(rows, separators=(",", ":")).encode()).hexdigest()
        return PRFetchResult(values, "wows_numbers", is_fallback, int(time.time()), content_hash)

    @staticmethod
    def _parse_payload(payload: dict) -> dict[int, ExpectedShipValues]:
        data = payload.get("data") if isinstance(payload, dict) else {}
        if not isinstance(data, dict):
            return {}
        result: dict[int, ExpectedShipValues] = {}
        for sid_str, val in data.items():
            if not isinstance(val, dict):
                continue
            try:
                avg_dmg = float(val.get("average_damage_dealt") or 0.0)
                avg_frags = float(val.get("average_frags") or 0.0)
                win_rate = float(val.get("win_rate") or 0.0)
            except (TypeError, ValueError):
                continue
            if (
                math.isfinite(avg_dmg)
                and math.isfinite(avg_frags)
                and math.isfinite(win_rate)
                and avg_dmg >= 100.0
                and avg_frags >= 0.01
                and 1.0 <= win_rate <= 99.0
            ):
                result[int(sid_str)] = ExpectedShipValues(
                    ship_id=int(sid_str),
                    average_damage=avg_dmg,
                    average_frags=avg_frags,
                    win_rate=win_rate,
                )
        return result
